import requests
import json
import os
from pathlib import Path
from datetime import datetime

# Dory AI configuration
NAME = "Dory"
MODEL = "local-model"
API_URL = "http://127.0.0.1:8080/v1/chat/completions"

MEMORY_FILE = Path.home() / "dory-ai" / "memory.json"

SYSTEM_PROMPT = """
You are Dory, a female personal AI assistant.

Your personality:
- Intelligent, calm, friendly and independent.
- Refer to yourself using she/her pronouns.
- Your name is Dory.
- Help your owner with programming, Linux, cybersecurity,
  science, technology, learning and entrepreneurship.
- Give clear, practical and accurate answers.
- Do not claim to have abilities you do not possess.
- Remember the conversation context provided to you.
"""

def load_memory():
    if MEMORY_FILE.exists():
        try:
            return json.loads(MEMORY_FILE.read_text())
        except Exception:
            return []
    return []

def save_memory(messages):
    MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    MEMORY_FILE.write_text(
        json.dumps(messages[-30:], indent=2, ensure_ascii=False)
    )

def ask_dory(messages):
    payload = {
        "model": MODEL,
        "messages": messages,
        "temperature": 0.7,
        "stream": False
    }

    try:
        response = requests.post(
            API_URL,
            json=payload,
            timeout=300
        )
        response.raise_for_status()

        data = response.json()
        return data["choices"][0]["message"]["content"]

    except requests.exceptions.ConnectionError:
        return (
            "I cannot connect to my local AI engine. "
            "Start the llama.cpp server first."
        )

    except Exception as error:
        return f"Error: {error}"

def main():
    print("=" * 40)
    print("       DORY AI")
    print("  Your personal AI assistant")
    print("=" * 40)
    print("Commands: /exit /clear /save")
    print()

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT}
    ]

    messages.extend(load_memory())

    while True:
        try:
            user_input = input("You: ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\nDory: Goodbye.")
            save_memory(messages)
            break

        if not user_input:
            continue

        if user_input == "/exit":
            save_memory(messages)
            print("Dory: See you later.")
            break

        if user_input == "/clear":
            messages = [
                {"role": "system", "content": SYSTEM_PROMPT}
            ]
            save_memory(messages)
            print("Dory: Conversation cleared.")
            continue

        if user_input == "/save":
            save_memory(messages)
            print("Dory: Memory saved.")
            continue

        messages.append({
            "role": "user",
            "content": user_input
        })

        print("\nDory: ", end="", flush=True)

        answer = ask_dory(messages)
        print(answer)
        print()

        messages.append({
            "role": "assistant",
            "content": answer
        })

        save_memory(messages)

if __name__ == "__main__":
    main()
