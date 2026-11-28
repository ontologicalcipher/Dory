#!/usr/bin/env python
"""Local bridge for Dory's existing byte-level Transformer checkpoint.
Runs in Termux; the Android app sends requests to 127.0.0.1:8765.
"""
from pathlib import Path
import json
import threading

from flask import Flask, jsonify, request
import torch

from dory_model import DoryModel, DoryConfig

ROOT = Path.home() / "dory-ai" / "research" / "Dory"
CHECKPOINT = ROOT / "checkpoints" / "dory.pt"
MEMORY_FILE = Path.home() / "dory-ai" / "memory.json"
SYSTEM = (
    "You are Dory, a female personal AI assistant. Refer to yourself as she/her. "
    "Be calm, practical, accurate, and help with software, Linux, science, learning, "
    "technology, and entrepreneurship. Do not claim abilities you do not have."
)

app = Flask(__name__)
lock = threading.RLock()
model = None
config = None

def load_model():
    global model, config
    if not CHECKPOINT.exists():
        raise FileNotFoundError(f"Missing checkpoint: {CHECKPOINT}")
    checkpoint = torch.load(CHECKPOINT, map_location="cpu", weights_only=False)
    cfg = DoryConfig()
    for key, value in checkpoint.get("config", {}).items():
        setattr(cfg, key, value)
    new_model = DoryModel(cfg)
    new_model.load_state_dict(checkpoint["model_state_dict"])
    new_model.eval()
    model, config = new_model, cfg
    return "loaded"

def read_memory():
    try:
        data = json.loads(MEMORY_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []

def write_memory(items):
    MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    MEMORY_FILE.write_text(json.dumps(items[-20:], ensure_ascii=False, indent=2), encoding="utf-8")

def generate_reply(message):
    if model is None:
        load_model()
    history = read_memory()
    prompt = SYSTEM + "\n"
    for item in history[-4:]:
        role = "User" if item.get("role") == "user" else "Dory"
        prompt += f"{role}: {item.get('content','')}\n"
    prompt += f"User: {message}\nDory:"
    token_list = list(prompt.encode("utf-8"))[-config.block_size:]
    tokens = torch.tensor([token_list], dtype=torch.long)
    prompt_length = tokens.shape[1]
    temperature = 0.85
    with torch.no_grad():
        for _ in range(120):
            context = tokens[:, -config.block_size:]
            logits, _ = model(context)
            next_logits = logits[:, -1, :] / temperature
            # modest top-k sampling
            k = min(40, next_logits.size(-1))
            values, _ = torch.topk(next_logits, k)
            cutoff = values[:, -1].unsqueeze(-1)
            next_logits[next_logits < cutoff] = -float("inf")
            probs = torch.softmax(next_logits, dim=-1)
            next_token = torch.multinomial(probs, num_samples=1)
            tokens = torch.cat([tokens, next_token], dim=1)
    generated = bytes(tokens[0, prompt_length:].tolist())
    reply = generated.decode("utf-8", errors="replace").strip()
    # stop if the model begins a new role label
    for marker in ("\nUser:", "\nDory:"):
        if marker in reply:
            reply = reply.split(marker, 1)[0].strip()
    return reply or "(Dory generated an empty response)"

@app.get("/health")
def health():
    return jsonify({"status": "ok", "checkpoint": str(CHECKPOINT), "loaded": model is not None})

@app.post("/reload")
def reload_model():
    with lock:
        try:
            return jsonify({"status": load_model()})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500

@app.post("/chat")
def chat():
    payload = request.get_json(silent=True) or {}
    message = str(payload.get("message", "")).strip()
    if not message:
        return jsonify({"error": "message is required"}), 400
    with lock:
        try:
            answer = generate_reply(message)
            memory = read_memory()
            memory.extend([
                {"role": "user", "content": message},
                {"role": "assistant", "content": answer},
            ])
            write_memory(memory)
            return jsonify({"reply": answer})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500

if __name__ == "__main__":
    load_model()
    app.run(host="127.0.0.1", port=8765, debug=False, threaded=False)
