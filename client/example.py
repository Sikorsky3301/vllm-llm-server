import os

from dotenv import load_dotenv
import mlflow
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

load_dotenv()

NGINX_BASE_URL = os.environ.get("NGINX_BASE_URL", "http://localhost:8000/v1")
NGINX_API_KEY = os.environ["NGINX_API_KEY"]
MODEL_NAME = os.environ.get("MODEL_NAME", "Qwen/Qwen3-4B-Instruct")
MLFLOW_TRACKING_URI = os.environ.get("MLFLOW_TRACKING_URI", "http://localhost:5000")

print(f"[1/5] Connecting to MLflow at {MLFLOW_TRACKING_URI} ...", flush=True)
mlflow.set_tracking_uri(MLFLOW_TRACKING_URI)
print("[2/5] Setting experiment ...", flush=True)
mlflow.set_experiment("conversation")
print("[3/5] Enabling autolog ...", flush=True)
mlflow.langchain.autolog()

print(f"[4/5] Building ChatOpenAI client for {NGINX_BASE_URL} ...", flush=True)
llm = ChatOpenAI(
    base_url=NGINX_BASE_URL,
    api_key=NGINX_API_KEY,
    model=MODEL_NAME,
    temperature=0.7,
)
print("[5/5] Setup done. Starting chat calls ...", flush=True)


def run_chat(messages, run_name):
    print(f"--> starting run: {run_name}", flush=True)
    with mlflow.start_run(run_name=run_name):
        print("--> calling llm.invoke() ...", flush=True)
        response = llm.invoke(messages)
        print(f"\n=== {run_name} ===")
        print(response.content)
        return response


if __name__ == "__main__":
    run_chat(
        [
            SystemMessage(content="You are a concise, helpful assistant."),
            HumanMessage(content="what is LLM?"),
        ],
        run_name="LLM Overview",
    )

