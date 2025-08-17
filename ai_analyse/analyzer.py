import os
import json
import requests
import tkinter as tk
from tkinter import filedialog, messagebox
import customtkinter as ctk
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
import matplotlib.pyplot as plt

# -----------------------
# AI 配置
# -----------------------
DASHSCOPE_API_KEY = "sk-b58812b7c7e34bcfbfc64d507f105d9f"
MODEL = "qwen-turbo"
BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"

# -----------------------
# JSON / log 解析器
# -----------------------
def parse_pythontracer_json(filepath):
    with open(filepath, "r", encoding="utf-8") as f:
        data = json.load(f)
    function_time = {}
    for entry in data:
        name = entry.get("name")
        ts_start = entry.get("ts_start", 0)
        ts_end = entry.get("ts_end", 0)
        dur_ms = (ts_end - ts_start) / 1e6
        if name:
            function_time[name] = function_time.get(name, 0) + dur_ms
    return function_time

def parse_cupti_log(filepath):
    function_time = {}
    with open(filepath, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
                name = entry.get("name")
                dur_ns = entry.get("dur_ns", 0)
                dur_ms = dur_ns / 1e6
                if name:
                    function_time[name] = function_time.get(name, 0) + dur_ms
            except Exception as e:
                print(f"[WARN] 跳过行解析失败: {e}")
    return function_time

def parse_json_file(filepath):
    with open(filepath, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        if data and "ts_start" in data[0] and "ts_end" in data[0]:
            return parse_pythontracer_json(filepath)
        elif data and "name" in data[0]:
            return parse_cupti_log(filepath)
        else:
            return {}
    return {}

def aggregate_files(filepaths):
    agg = {}
    for fp in filepaths:
        if fp.endswith(".log"):
            data = parse_cupti_log(fp)
        elif fp.endswith(".json"):
            data = parse_json_file(fp)
        else:
            continue
        for k, v in data.items():
            agg[k] = agg.get(k, 0) + v
    return sorted(agg.items(), key=lambda x: x[1], reverse=True)

# -----------------------
# AI 分析
# -----------------------
def ai_analysis(filepaths):
    all_events = []
    for fp in filepaths:
        try:
            with open(fp, "r", encoding="utf-8") as f:
                try:
                    data = json.load(f)
                    if isinstance(data, list):
                        all_events.extend(data)
                except:
                    f.seek(0)
                    for line in f:
                        try:
                            all_events.append(json.loads(line))
                        except:
                            continue
        except Exception as e:
            print(f"[WARN] AI分析无法读取 {fp}: {e}")

    summary = f"总事件数量: {len(all_events)}\n"
    cuda_events = [e for e in all_events if "cuda" in e.get("name","").lower()]
    summary += f"CUDA 相关事件: {len(cuda_events)}\n"

    # ---------- 调用 Qwen ----------
    prompt = (
        "以下是 GPU/CPU trace 日志的一部分，请帮我分析性能瓶颈、热点函数，并给优化建议。\n"
        f"事件样本:\n{json.dumps(all_events[:50], ensure_ascii=False, indent=2)}"
    )

    try:
        resp = requests.post(
            f"{BASE_URL}/chat/completions",
            headers={
                "Authorization": f"Bearer {DASHSCOPE_API_KEY}",
                "Content-Type": "application/json"
            },
            json={
                "model": MODEL,
                "messages": [
                    {"role": "system", "content": "你是专业的性能优化助手"},
                    {"role": "user", "content": prompt}
                ]
            },
            timeout=60
        )
        data = resp.json()
        ai_text = data["choices"][0]["message"]["content"]
        summary += "\n\n[Qwen AI 分析]\n" + ai_text
    except Exception as e:
        summary += f"\n\n[AI 调用失败] {e}"

    return summary

# -----------------------
# GUI
# -----------------------
class AnalyzerGUI(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("AI Trace 分析仪表盘")
        self.geometry("1000x700")
        self.configure(fg_color="#1f1f2f")
        self.files = []

        # 顶部按钮
        self.btn_frame = ctk.CTkFrame(self, fg_color="#2b2b3b", height=50)
        self.btn_frame.pack(fill="x", pady=10)
        self.add_btn = ctk.CTkButton(self.btn_frame, text="选择文件", command=self.select_files)
        self.add_btn.pack(side="left", padx=10)
        self.analyze_btn = ctk.CTkButton(self.btn_frame, text="分析文件", command=self.analyze_files)
        self.analyze_btn.pack(side="left", padx=10)

        # 文件显示
        self.file_listbox = ctk.CTkTextbox(self, height=80)
        self.file_listbox.pack(fill="x", padx=10, pady=10)

        # 分析结果显示
        self.result_frame = ctk.CTkFrame(self)
        self.result_frame.pack(fill="both", expand=True, padx=10, pady=10)

        self.result_listbox = ctk.CTkTextbox(self.result_frame, width=400)
        self.result_listbox.pack(side="left", fill="y", padx=(0,10))

        # 图表显示面板
        self.fig, self.ax = plt.subplots(figsize=(6,5))
        self.canvas = FigureCanvasTkAgg(self.fig, master=self.result_frame)
        self.canvas.get_tk_widget().pack(side="right", fill="both", expand=True)

    def select_files(self):
        fps = filedialog.askopenfilenames(
            title="选择 log / JSON 文件",
            filetypes=[("Log/JSON Files", "*.log *.json"), ("All Files", "*.*")]
        )
        if fps:
            self.files = list(fps)
            self.file_listbox.delete("0.0", tk.END)
            for f in self.files:
                self.file_listbox.insert(tk.END, f + "\n")

    def analyze_files(self):
        if not self.files:
            messagebox.showwarning("提示", "请先选择文件")
            return
        self.result_listbox.delete("0.0", tk.END)

        # 聚合统计
        agg = aggregate_files(self.files)
        if not agg:
            self.result_listbox.insert(tk.END, "未解析到有效事件\n")
            self.ax.clear()
            self.canvas.draw()
            return

        self.result_listbox.insert(tk.END, f"{'Function Name':40} | {'Total Duration (ms)'}\n")
        self.result_listbox.insert(tk.END, "-"*70 + "\n")
        for name, dur in agg[:50]:
            self.result_listbox.insert(tk.END, f"{name:40} | {dur:.3f}\n")

        # AI 分析结果
        self.result_listbox.insert(tk.END, "\n[AI 分析]\n")
        ai_summary = ai_analysis(self.files)
        self.result_listbox.insert(tk.END, ai_summary + "\n")

        # 柱状图
        self.ax.clear()
        funcs, times = zip(*agg[:20])
        self.ax.barh(funcs[::-1], times[::-1], color="#1f77b4")
        self.ax.set_xlabel("Duration (ms)")
        self.ax.set_title("Top Functions by Duration")
        self.fig.tight_layout()
        self.canvas.draw()

# -----------------------
# 主程序
# -----------------------
if __name__ == "__main__":
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    app = AnalyzerGUI()
    app.mainloop()
