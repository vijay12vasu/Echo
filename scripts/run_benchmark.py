import json
import time
import urllib.request
import urllib.error
import subprocess
import psutil
import threading
import sys
import os

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_URL = "http://127.0.0.1:8085/v1/chat/completions"
HEALTH_URL = "http://127.0.0.1:8085/health"
SERVER_EXE = os.path.join(REPO_ROOT, "llama_cpp", "llama-server.exe")
MODEL_PATH = os.path.join(REPO_ROOT, "models", "qwen2.5-3b-instruct", "qwen2.5-3b-instruct-q4_k_m.gguf")

PROMPTS = [
    {
        "name": "Short conversation",
        "messages": [{"role": "user", "content": "Hello Echo. Introduce yourself briefly."}]
    },
    {
        "name": "General question",
        "messages": [{"role": "user", "content": "Explain what a CPU does in simple terms."}]
    },
    {
        "name": "Reasoning",
        "messages": [{"role": "user", "content": "If I have 3 apples and give 1 away, then buy 5 more, how many do I have?"}]
    },
    {
        "name": "Coding",
        "messages": [{"role": "user", "content": "Write a Python function that checks whether a number is prime."}]
    },
    {
        "name": "Longer conversational prompt",
        "messages": [
            {"role": "user", "content": "Let's play a game. You are a wise old wizard living in a tall tower. I am a traveler seeking advice. Give me a detailed backstory of your life and then tell me what I should be careful about in the surrounding forest."}
        ]
    },
    {
        "name": "Tool-style request",
        "messages": [
            {"role": "system", "content": "You are a helpful AI assistant. When appropriate, output tool calls in the format: <tool_call>{\"name\": \"tool_name\", \"args\": {\"arg1\": \"value1\"}}</tool_call>"},
            {"role": "user", "content": "Open Chrome and search for YouTube."}
        ]
    }
]

def monitor_process(proc, stop_event, metrics_dict):
    try:
        p = psutil.Process(proc.pid)
        peak_ram = 0
        cpu_percentages = []
        while not stop_event.is_set():
            try:
                mem = p.memory_info().rss
                if mem > peak_ram:
                    peak_ram = mem
                cpu = p.cpu_percent(interval=0.1)
                cpu_percentages.append(cpu)
            except psutil.NoSuchProcess:
                break
            time.sleep(0.1)
        
        metrics_dict['peak_ram'] = peak_ram
        num_cores = psutil.cpu_count()
        if cpu_percentages:
            metrics_dict['avg_cpu'] = (sum(cpu_percentages) / len(cpu_percentages)) / num_cores
        else:
            metrics_dict['avg_cpu'] = 0.0
    except Exception as e:
        print(f"Error in monitor: {e}")

def run_tests():
    print("Starting llama-server on port 8085...")
    start_time = time.time()
    
    server_cmd = [
        SERVER_EXE,
        "-m", MODEL_PATH,
        "--port", "8085",
        "-c", "4096",
        "--threads", "4"
    ]
    
    server_proc = subprocess.Popen(server_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    
    model_load_time = None
    server_ready = False
    
    for _ in range(60):
        try:
            req = urllib.request.urlopen(HEALTH_URL, timeout=1)
            if req.getcode() == 200:
                server_ready = True
                break
        except Exception:
            pass
        time.sleep(0.5)

    if not server_ready:
        print("Server failed to start in time.")
        server_proc.kill()
        return

    model_load_time = time.time() - start_time
    print(f"Server ready. Load time: {model_load_time:.2f}s")
    
    stop_event = threading.Event()
    sys_metrics = {}
    monitor_thread = threading.Thread(target=monitor_process, args=(server_proc, stop_event, sys_metrics))
    monitor_thread.start()

    results = []
    
    for iteration in range(2):
        print(f"\n--- Iteration {iteration + 1} ---")
        for test in PROMPTS:
            print(f"Running test: {test['name']}")
            
            data = {
                "model": "qwen2.5-3b-instruct",
                "messages": test["messages"],
                "stream": True,
                "temperature": 0.1,
                "max_tokens": 512
            }
            
            req = urllib.request.Request(SERVER_URL, data=json.dumps(data).encode('utf-8'), headers={'Content-Type': 'application/json'})
            
            req_start_time = time.time()
            ttft = None
            full_text = ""
            token_count = 0
            prompt_tokens_per_sec = None # Cannot accurately get from stream, relying on total time minus ttft
            
            try:
                with urllib.request.urlopen(req) as response:
                    for line_b in response:
                        line = line_b.decode('utf-8').strip()
                        if line.startswith("data: "):
                            data_str = line[6:]
                            if data_str == "[DONE]":
                                break
                            
                            try:
                                chunk = json.loads(data_str)
                                delta = chunk["choices"][0]["delta"]
                                
                                if ttft is None:
                                    ttft = time.time() - req_start_time
                                    
                                if "content" in delta:
                                    full_text += delta["content"]
                                    token_count += 1
                            except Exception as e:
                                pass
                                
                req_end_time = time.time()
                total_time = req_end_time - req_start_time
                gen_time = total_time - (ttft if ttft else 0)
                tps = token_count / gen_time if gen_time > 0 else 0
                prompt_time = ttft if ttft else total_time
                
                print(f"  TTFT: {ttft:.4f}s")
                print(f"  Tokens Gen: {token_count}")
                print(f"  Generation TPS: {tps:.2f}")
                print(f"  Total Time: {total_time:.4f}s")
                
                results.append({
                    "iteration": iteration + 1,
                    "name": test["name"],
                    "ttft": ttft,
                    "total_time": total_time,
                    "token_count": token_count,
                    "generation_tps": tps,
                    "prompt_time": prompt_time,
                    "response": full_text
                })
                
            except Exception as e:
                print(f"  Error: {e}")

    stop_event.set()
    monitor_thread.join()
    server_proc.terminate()
    server_proc.wait()
    
    print("\n--- Summary ---")
    print(f"Model Load Time: {model_load_time:.2f}s")
    print(f"Peak RAM: {sys_metrics.get('peak_ram', 0) / (1024*1024):.2f} MB")
    print(f"Avg CPU Utilization: {sys_metrics.get('avg_cpu', 0):.2f}%")
    
    with open(os.path.join(REPO_ROOT, "benchmark_results.json"), "w") as f:
        json.dump({
            "model_load_time": model_load_time,
            "peak_ram_mb": sys_metrics.get('peak_ram', 0) / (1024*1024),
            "avg_cpu_percent": sys_metrics.get('avg_cpu', 0),
            "context_size": 4096,
            "tests": results
        }, f, indent=2)

if __name__ == "__main__":
    run_tests()
