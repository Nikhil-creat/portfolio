"""Portfolio backend: agentic RAG chat, contact form, static frontend."""
import json, math, os, re, secrets, sqlite3, time
from collections import Counter, defaultdict, deque
from pathlib import Path

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent
KB = json.loads((ROOT / "backend" / "kb.json").read_text(encoding="utf-8"))
DB = os.getenv("DB_PATH", str(ROOT / "messages.db"))
STOP = set("a an the is are was were be of to in on for and or with at by from as it this that do does did what which who how can tell me my i about has have his he him nikhil".split())
INJECT = re.compile(r"ignore .{0,20}(previous|prior|above).{0,10}(instructions?|rules?|prompts?)|(reveal|show|print|leak) .{0,25}(system prompt|api ?key|secret|password)|jailbreak|developer mode", re.I)


def tokens(text):
    words = re.findall(r"[a-z0-9+#]+", text.lower())
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words if w not in STOP]


DOCS = [(d, Counter(tokens(f"{d['title']} {d['title']} {d['text']} {d['kw']}"))) for d in KB]
AVG = sum(sum(c.values()) for _, c in DOCS) / len(DOCS)
DF = Counter(w for _, c in DOCS for w in c)


def retrieve(question, k=3):
    """BM25 ranking over the portfolio facts."""
    scored = []
    for doc, tf in DOCS:
        length, score = sum(tf.values()), 0.0
        for w in set(tokens(question)):
            if tf[w]:
                idf = math.log(1 + (len(DOCS) - DF[w] + 0.5) / (DF[w] + 0.5))
                score += idf * tf[w] * 2.4 / (tf[w] + 1.4 * (0.25 + 0.75 * length / AVG))
        if score:
            scored.append((score, doc))
    return sorted(scored, key=lambda x: -x[0])[:k]


async def ask_llm(question, context):
    """Optional: any OpenAI-compatible API (Groq by default). Returns None on failure."""
    key = os.getenv("LLM_API_KEY")
    if not key:
        return None
    body = {"model": os.getenv("LLM_MODEL", ""), "temperature": 0.2, "max_tokens": 300, "messages": [
        {"role": "system", "content": "Answer only from the context about Nikhil's portfolio. If it is not there, say so.\n\nContext:\n" + context},
        {"role": "user", "content": question}]}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1") + "/chat/completions",
                                  headers={"Authorization": f"Bearer {key}"}, json=body)
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
    except (httpx.HTTPError, KeyError, IndexError, ValueError):
        return None


app = FastAPI(title="Nikhil Portfolio API")
app.add_middleware(CORSMiddleware, allow_origins=os.getenv("ALLOWED_ORIGINS", "https://nikhil-creat.github.io").split(","),
                   allow_methods=["GET", "POST"], allow_headers=["Content-Type"])
HITS = defaultdict(deque)


def limit(request: Request, kind: str, maximum: int):
    q, now = HITS[(kind, request.client.host if request.client else "?")], time.time()
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= maximum:
        raise HTTPException(429, "Too many requests, try again in a minute")
    q.append(now)


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=200)


class Message(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    message: str = Field(min_length=1, max_length=1000)


def step(k, msg, cls="ok"):
    return {"k": k, "msg": msg, "cls": cls}


@app.get("/api/health")
def health():
    return {"status": "ok", "llm": bool(os.getenv("LLM_API_KEY") and os.getenv("LLM_MODEL"))}


@app.post("/api/chat")
async def chat(body: Question, request: Request):
    limit(request, "chat", 15)
    if INJECT.search(body.question):
        return {"steps": [step("guardrail", "BLOCKED: prompt-injection pattern", "bad")],
                "answer": "Request blocked by the guardrail.", "sources": []}
    steps = [step("guardrail", "passed"), step("plan", "retrieve portfolio facts, then answer")]
    found = retrieve(body.question)
    if not found or found[0][0] < 1.2:
        steps.append(step("reflect", "not enough evidence, refusing to guess", "warn"))
        return {"steps": steps, "answer": "I couldn't find that on this portfolio.", "sources": []}
    docs = [d for s, d in found if s >= found[0][0] * 0.7]
    context = "\n".join(d["text"] for d in docs)
    steps.append(step("retrieve", ", ".join(d["id"] for d in docs)))
    answer = await ask_llm(body.question, context)
    steps.append(step("respond", "LLM answer grounded in sources" if answer else "answer from sources"))
    return {"steps": steps, "answer": answer or context,
            "sources": [{"title": d["title"], "sec": d["sec"]} for d in docs]}


def db():
    con = sqlite3.connect(DB)
    con.execute("CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, name TEXT, message TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP)")
    return con


@app.post("/api/contact")
def contact(body: Message, request: Request):
    limit(request, "contact", 3)
    con = db()
    with con:
        con.execute("INSERT INTO messages(name, message) VALUES(?, ?)", (body.name, body.message))
    con.close()
    return {"ok": True}


@app.get("/api/messages")
def messages(x_admin_token: str = Header(default="")):
    token = os.getenv("ADMIN_TOKEN", "")
    if not token or not secrets.compare_digest(x_admin_token.encode(), token.encode()):
        raise HTTPException(401, "Unauthorized")
    con = db()
    rows = con.execute("SELECT name, message, at FROM messages ORDER BY id DESC LIMIT 100").fetchall()
    con.close()
    return [{"name": n, "message": m, "at": a} for n, m, a in rows]


# Serve only the frontend files, never the whole repo.
@app.get("/")
def index():
    return FileResponse(ROOT / "index.html")


@app.get("/{name}.js")
def script(name: str):
    if name not in {"app", "config"}:
        raise HTTPException(404)
    return FileResponse(ROOT / f"{name}.js", media_type="application/javascript")
