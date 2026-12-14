# AI PR Reviewer

[![Render Deployment](https://img.shields.io/badge/Deployment-Live-success?style=for-the-badge&logo=render&logoColor=white)](https://ai-pr-reviewer-fkn8.onrender.com)
[![Python](https://img.shields.io/badge/Python-3.10+-blue?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.109+-green?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Gemini AI](https://img.shields.io/badge/AI-Gemini%202.0-purple?style=for-the-badge&logo=google-gemini&logoColor=white)](https://deepmind.google/technologies/gemini/)

> **Your 24/7 AI Pair Programmer.**
>
> Automated, intelligent code reviews that catch bugs, security flaws, and style issues *before* a human ever has to look at them.

---

## Features

* **Instant Feedback:** Reviews Pull Requests automatically as soon as they are opened or updated.
* **Security First:** Detects hardcoded secrets, injection vulnerabilities, and unsafe dependencies.
* **Code Quality:** Enforces clean code principles (DRY, SOLID) and Pythonic idioms.
* **Natural Interaction:** Posts comments directly on the PR line-by-line, acting like a human reviewer.
* **Cloud-Native:** Fully deployed on **Render** with a serverless architecture.

---

##  Architecture

The system operates on an event-driven architecture using **Webhooks**:

```mermaid
graph LR
    A[User Opens PR] -->|Webhook Event| B(FastAPI Server)
    B -->|Fetch Diff| C[GitHub API]
    B -->|Analyze Code| D[Google Gemini ]
    D -->|Generate Review| B
    B -->|Post Comment| A
```

1. **Trigger:** GitHub sends a payload to the deployed FastAPI endpoint.
2. **Extraction:** The agent parses the diff to understand *exactly* what changed.
3. **Reasoning:** The context is sent to **Google Gemini**, which acts as a Senior Engineer persona.
4. **Action:** The feedback is formatted and posted back to the PR via the GitHub API.

---

##  Tech Stack

* **Core:** Python 3.12
* **Framework:** FastAPI (High-performance Async API)
* **LLM Engine:** Google Gemini Pro (via `google-generativeai`)
* **Integration:** PyGithub, GitHub Webhooks
* **Deployment:** Render (Cloud Hosting), Uvicorn (ASGI Server)

---

##  Quick Start (Local Development)

### Prerequisites

* Python 3.10+
* A GitHub Personal Access Token (Repo scope)
* A Google AI Studio Key

### 1. Clone the Repository

```bash
git clone https://github.com/Somsubhra-Nandi/ai-pr-reviewer.git
cd ai-pr-reviewer
```

### 2. Set up Environment

Create a `.env` file in the root directory:

Copy `.env.example` to `.env` and fill in your keys (`.env` is gitignored, never commit it):

```env
GITHUB_TOKEN=ghp_your_github_token_here
MY_NEW_GEMINI_KEY=your_gemini_key_here
GITHUB_WEBHOOK_SECRET=your_local_secret
```

The other variables in `.env.example` (prices and caps) have sensible defaults; see [Usage tracking and caps](#usage-tracking-and-caps).

### 3. Install Dependencies

```bash
pip install -r requirements.txt
```

### 4. Run the Server

```bash
uvicorn src.main:app --reload
```

*The server will start at `http://localhost:8000`.*

### 5. Run the Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The tests mock Gemini and GitHub, so they need no keys or network.

---

## Usage tracking and caps

Every review records how many tokens it used, how long the Gemini call took and what it cost.

**What is measured**

* **Tokens:** read from Gemini's `usage_metadata` (`prompt_token_count`, `candidates_token_count`, `total_token_count`). If Gemini doesn't return them, they are recorded as `null`; nothing is estimated.
* **Latency:** wall-clock time of the Gemini call only, measured with `time.perf_counter()`.
* **Cost:** `prompt_tokens x input price + output tokens x output price`, with prices from env vars. Output is billed as `total - prompt`, which includes hidden "thinking" tokens.

**Caps (checked before calling Gemini)**

1. The prompt is counted with `model.count_tokens()`.
2. If it is over `MAX_INPUT_TOKENS_PER_REQUEST`, or the worst-case cost (input + `MAX_OUTPUT_TOKENS`) is over `MAX_COST_PER_REQUEST_USD`, the review switches to **summary mode**: unchanged context lines are removed from the diff and Gemini is asked for a short, high-level review (max 5 sentences, max 3 critical/high findings).
3. If summary mode is still over a cap, Gemini is not called and the bot posts a short "PR too large for automated review" comment.

Tracking is fail-open: if token counting or usage parsing fails, the review still runs and the error is logged.

**Reporting**

* Each review logs one JSON line (`"event": "review_usage"`) with repo, PR number, mode, persona, tokens, latency, cost and which cap was hit. The diff, prompt and secrets are never logged.
* The PR comment ends with a footer: tokens, latency, estimated cost and model.
* `GET /metrics` returns totals since startup: reviews, skipped, total tokens, total cost, average latency, caps hit. **It is in-memory, so it resets on every restart or redeploy**, and each worker process keeps its own totals.

| Variable | Default | Meaning |
|---|---|---|
| `GEMINI_MODEL` | `gemini-flash-latest` | Gemini model name |
| `GEMINI_INPUT_PRICE_PER_1M` | `0.30` | USD per 1M input tokens |
| `GEMINI_OUTPUT_PRICE_PER_1M` | `2.50` | USD per 1M output tokens |
| `MAX_INPUT_TOKENS_PER_REQUEST` | `100000` | Max prompt tokens per review |
| `MAX_OUTPUT_TOKENS` | `8192` | Max tokens Gemini may generate |
| `MAX_COST_PER_REQUEST_USD` | `0.05` | Max worst-case cost per review |

Prices are estimates; check [Gemini pricing](https://ai.google.dev/pricing) for your model.

---

##  Deployment

This project is configured for **Render** (or any Docker-compatible platform).

1. **New Web Service:** Connect your GitHub repo.
2. **Build Command:** `pip install -r requirements.txt`
3. **Start Command:** `uvicorn src.main:app --host 0.0.0.0 --port $PORT`
4. **Environment Variables:** Add your `GITHUB_TOKEN`, `MY_NEW_GEMINI_KEY` and `GITHUB_WEBHOOK_SECRET` in the dashboard (plus any price/cap overrides from `.env.example`).

---

##  Roadmap: The "Senior" Update

We are actively developing **RAG (Retrieval-Augmented Generation)** capabilities to make the bot "learn" from your team.

* [ ] **Vector Memory (Pinecone):** Store feedback from *human* senior engineers.
* [ ] **Contextual Learning:** If a senior dev corrects the bot, the bot remembers that preference for next time.
* [ ] **Project-Specific Guidelines:** Upload your `CONTRIBUTING.md` so the bot enforces *your* specific style guide, not just generic PEP-8.

---

## Contributing

PRs are welcome! (And yes, the AI will review your PR ).

1. Fork the project.
2. Create your feature branch (`git checkout -b feature/AmazingFeature`).
3. Commit your changes.
4. Push to the branch.
5. Open a Pull Request.

##  License

Distributed under the MIT License. See `LICENSE` for more information.

---

<p align="center">
Built  by <a href="https://github.com/Somsubhra-Nandi">Somsubhra Nandi</a>
</p>
