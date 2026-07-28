import os

from dotenv import load_dotenv
import mlflow
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

load_dotenv()

NGINX_BASE_URL = os.environ.get("NGINX_BASE_URL", "http://localhost:8000/v1")
NGINX_API_KEY = os.environ["NGINX_API_KEY"]
MODEL_NAME = os.environ.get("MODEL_NAME", "Qwen/Qwen3-4B-Instruct")
MLFLOW_TRACKING_URI = os.environ.get("MLFLOW_TRACKING_URI", "http://localhost:5000")

mlflow.set_tracking_uri(MLFLOW_TRACKING_URI)
mlflow.set_experiment("conversation")
mlflow.langchain.autolog()

llm = ChatOpenAI(
    base_url=NGINX_BASE_URL,
    api_key=NGINX_API_KEY,
    model=MODEL_NAME,
    temperature=0.7,
)

history = [SystemMessage(content="You are a concise, helpful assistant.")]

print(f"Chatting with {MODEL_NAME} via {NGINX_BASE_URL}")
print("Type a message and press Enter. Type 'exit' or 'quit' to stop.\n")

turn = 0
while True:
    try:
        user_input = input("you> ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        break

    if not user_input:
        continue
    if user_input.lower() in {"exit", "quit"}:
        break

    turn += 1
    history.append(HumanMessage(content=user_input))

    with mlflow.start_run(run_name=f"chat-turn-{turn}"):
        response = llm.invoke(history)

    history.append(AIMessage(content=response.content))
    print(f"assistant> {response.content}")

    usage = response.usage_metadata
    if usage:
        print(
            f"    [tokens: prompt={usage['input_tokens']} "
            f"generated={usage['output_tokens']} "
            f"total={usage['total_tokens']}]"
        )
    print()

print("Session ended.")
