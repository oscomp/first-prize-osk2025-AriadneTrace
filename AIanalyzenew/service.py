from flask import Flask,request,jsonify,send_from_directory
from flask_cors import CORS
import os
from transformers import AutoModelForCausalLM,AutoTokenizer
import torch
from collections import defaultdict
import numpy as np
import http.server
import socketserver
from threading import Thread


class LocalAIService:
    def __init__(self,host='127.0.0.1',port=5000):
        self.host=host
        self.port=port
        self.BASE_DIR=os.path.dirname(os.path.abspath(__file__))
        self.app=Flask(__name__)
        CORS(self.app)
        self.tokenizer=AutoTokenizer.from_pretrained(os.path.join(self.BASE_DIR, "static/models/gpt-oss-20b"), trust_remote_code=True)
        self.model = AutoModelForCausalLM.from_pretrained(os.path.join(self.BASE_DIR, "static/models/gpt-oss-20b"), trust_remote_code=True)
        self._register_routes()

    def _register_routes(self):
        @self.app.route('/analyze', methods=['POST'])
        def analyze_endpoint():
            data=request.json
            events=data.get('events', [])
            report=self.analyze_events(events)
            return jsonify({"message": report})
        
        @self.app.route('/')
        def index():
            return send_from_directory(os.path.join(self.BASE_DIR, 'static'), 'index.html')
        

    def analyze_events(self, events):
        """
        分析 traceEvents，支持交错事件 (B/E)。
        输出函数耗时统计并用模型生成优化建议。
        """
        function_time = defaultdict(float)
        category_time = defaultdict(float)
        thread_time = defaultdict(float)
        active_events = defaultdict(list)

        for e in events:
            ph = e.get('ph')
            ts = e.get('ts', 0)
            name = e.get('name', 'unknown')
            cat = e.get('cat', 'unknown')
            tid = e.get('tid', 0)

            key = (tid, name)
            if ph == "B":
                active_events[key].append(ts)
            elif ph == "E" and active_events[key]:
                start_ts = active_events[key].pop()
                dur = ts - start_ts
                function_time[name] += dur
                category_time[cat] += dur
                thread_time[tid] += dur

        # 统计前 5 个函数耗时
        top_funcs = sorted(function_time.items(), key=lambda x: x[1], reverse=True)[:5]
        top_categories = sorted(category_time.items(), key=lambda x: x[1], reverse=True)
        top_threads = sorted(thread_time.items(), key=lambda x: x[1], reverse=True)

        summary = "\nTop 5 函数耗时:\n" + "\n".join([f"- {name}: {dur:.2f} μs" for name, dur in top_funcs])
        summary += "\n\n按类别统计耗时:\n" + "\n".join([f"- {cat}: {dur:.2f} μs" for cat, dur in top_categories])
        summary += "\n\n按线程统计耗时:\n" + "\n".join([f"- tid {tid}: {dur:.2f} μs" for tid, dur in top_threads])
        prompt = f"""以下是 traceEvents 中最耗时的前 5 个函数：
    {summary}

    请你作为一位资深性能优化专家，请用中文完成以下任务：
    1. 指出明显的性能热点；
    2. 判断是否存在递归、重复计算或资源浪费；
    3. 针对最耗时的前几个函数提出可行的优化建议；
    用中文回答
    """

        # 模型推理
        inputs = self.tokenizer(prompt, return_tensors="pt")
        with torch.no_grad():
            outputs = self.model.generate(
                **inputs,
                max_new_tokens=1000,
                do_sample=True,
                temperature=1
            )
        result = self.tokenizer.decode(outputs[0], skip_special_tokens=True)
        return result
    
    def run(self):
        print(f"Local AI service running at http://{self.host}:{self.port}")
        self.app.run(host=self.host, port=self.port)


class PerfettoServer:
    def __init__(self, host='127.0.0.1', port=10000, web_dir=None):
        self.host=host
        self.port=port
        self.web_dir=web_dir or os.path.join(os.path.dirname(__file__), 'perfetto')

    def run(self):
        os.chdir(self.web_dir)
        Handler = http.server.SimpleHTTPRequestHandler
        httpd = socketserver.TCPServer((self.host, self.port), Handler)
        print(f"Perfetto web UI serving at http://{self.host}:{self.port}/ ... Ctrl+C to stop.")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        httpd.server_close()
        print("Perfetto web UI closed.")


def run_both():
    # 用线程同时启动两个服务
    ai_service = LocalAIService()
    perfetto_service = PerfettoServer()

    t1 = threading.Thread(target=ai_service.run)
    t2 = threading.Thread(target=perfetto_service.run)
    t1.start()
    t2.start()
    t1.join()
    t2.join()