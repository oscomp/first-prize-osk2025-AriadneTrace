# from flask import Flask, request, jsonify,send_from_directory
# from transformers import AutoModelForCausalLM, AutoTokenizer
# import torch
# from flask_cors import CORS
# import os
# from collections import defaultdict
# import numpy as np
# from sklearn.cluster import KMeans

# #conda activate flask_env
# #D:\software\miniconda3\envs\flask_env\python.exe
# # D:\software\miniconda3\envs\flask_env\python.exe analyze.py

# BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# app = Flask(__name__)
# CORS(app)  # 允许跨域请求，如果前端和后端不在同一端口

# # 加载模型和分词器（只加载一次）
# # tokenizer = AutoTokenizer.from_pretrained("./static/models/gpt-oss-20b")
# # model = AutoModelForCausalLM.from_pretrained("./static/models/gpt-oss-20b")

# tokenizer = AutoTokenizer.from_pretrained(
#     "./static/models/gpt-oss-20b",
#     trust_remote_code=True
# )

# model = AutoModelForCausalLM.from_pretrained(
#     "./static/models/gpt-oss-20b",
#     trust_remote_code=True
# )

# def analyze_events(events, tokenizer, model):
#     """
#     分析 traceEvents，支持交错事件 (B/E)。
#     输出函数耗时统计并用模型生成优化建议。
#     """
#     function_time = defaultdict(float)  # 按函数名累加耗时
#     category_time = defaultdict(float)  # 按 cat 累加耗时
#     thread_time = defaultdict(float)    # 按 tid 累加耗时

#     # 用于记录正在执行的事件 (tid, name) -> list of start_ts
#     active_events = defaultdict(list)

#     for e in events:
#         ph = e.get('ph')
#         ts = e.get('ts', 0)
#         name = e.get('name', 'unknown')
#         cat = e.get('cat', 'unknown')
#         tid = e.get('tid', 0)

#         key = (tid, name)
#         if ph == "B":
#             active_events[key].append(ts)
#         elif ph == "E":
#             if active_events[key]:
#                 start_ts = active_events[key].pop()  # 最近一次开始事件
#                 dur = ts - start_ts
#                 function_time[name] += dur
#                 category_time[cat] += dur
#                 thread_time[tid] += dur

#     # ----------------------------
#     # 统计前 5 个函数耗时
#     # ----------------------------
#     top_funcs = sorted(function_time.items(), key=lambda x: x[1], reverse=True)[:5]
#     top_categories = sorted(category_time.items(), key=lambda x: x[1], reverse=True)
#     top_threads = sorted(thread_time.items(), key=lambda x: x[1], reverse=True)

#     summary = "\nTop 5 函数耗时:\n" + "\n".join([f"- {name}: {dur:.2f} μs" for name, dur in top_funcs])
#     summary += "\n\n按类别统计耗时:\n" + "\n".join([f"- {cat}: {dur:.2f} μs" for cat, dur in top_categories])
#     summary += "\n\n按线程统计耗时:\n" + "\n".join([f"- tid {tid}: {dur:.2f} μs" for tid, dur in top_threads])
#     prompt = f"""以下是 traceEvents 中最耗时的前 5 个函数：
# {summary}

# 请你作为一位资深性能优化专家，请用中文完成以下任务：
# 1. 指出明显的性能热点；
# 2. 判断是否存在递归、重复计算或资源浪费；
# 3. 针对最耗时的前几个函数提出可行的优化建议；
# 用中文回答
# """

#     # 模型推理
#     inputs = tokenizer(prompt, return_tensors="pt")
#     with torch.no_grad():
#         outputs = model.generate(
#             **inputs,
#             max_new_tokens=1000,
#             do_sample=True,
#             temperature=1
#         )
#     result = tokenizer.decode(outputs[0], skip_special_tokens=True)
#     return result

# @app.route('/analyze', methods=['POST'])
# def analyze():
#     data = request.json
#     events = data.get('events', [])
#     report = analyze_events(events, tokenizer, model)
#     return jsonify({"message": report})

# # 提供前端页面
# @app.route('/')
# def index():
#     # 指向 static 文件夹里的 index.html
#     return send_from_directory(os.path.join(BASE_DIR, 'static'), 'index.html')

# if __name__ == '__main__':
#     app.run(port=5000)


from service import LocalAIService

if __name__=='__main__':
    service=LocalAIService(host='127.0.0.1',port=5000)
    service.run()

# from service import PerfettoServer

# if __name__=='__main__':
#     service=PerfettoServer(host='127.0.0.1',port=10000)
#     service.run()