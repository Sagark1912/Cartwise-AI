"""Checks the database and Claude settings in backend/.env. Never prints secrets.

Run from the backend folder:  .venv\\Scripts\\python -m app.check
"""
from sqlalchemy import func, select
from sqlalchemy.engine import make_url

from . import config


def check_database() -> bool:
    url = make_url(config.DATABASE_URL)
    where = f"PostgreSQL at {url.host}:{url.port}" if config.IS_POSTGRES else f"local SQLite file {url.database}"
    print(f"Database: {where}")
    try:
        from .db import Listing, Product, SessionLocal, init_db
        init_db()
        with SessionLocal() as db:
            products = db.scalar(select(func.count()).select_from(Product))
            listings = db.scalar(select(func.count()).select_from(Listing))
        print(f"  OK: tables ready ({products} products, {listings} listings)"
              + (", row level security on" if config.IS_POSTGRES else ""))
        return True
    except Exception as e:  # show the reason, not the connection string
        print(f"  FAILED: {type(e).__name__}: {str(e).splitlines()[0][:300]}")
        if config.IS_POSTGRES:
            print("  Tips: use the Session pooler URI from Supabase (Connect button), check the password,"
                  " and URL-encode special characters in it (@ -> %40, # -> %23).")
        return False


def check_gemini() -> bool:
    from google import genai
    from google.genai import errors
    from google.genai import types
    client = genai.Client(api_key=config.GEMINI_API_KEY, http_options=types.HttpOptions(timeout=60_000))
    try:
        resp = client.models.generate_content(model=config.GEMINI_MODEL, contents="Reply with the word ready.")
        print(f"Gemini model {config.GEMINI_MODEL}: OK ({(resp.text or '').strip()[:40]!r})")
        return True
    except errors.APIError as e:
        reasons = {400: "the API key looks invalid", 403: "the API key was rejected",
                   404: "model not found", 429: "free-tier rate limit hit; wait a minute and retry"}
        print(f"Gemini model {config.GEMINI_MODEL}: FAILED ({e.code}), {reasons.get(e.code, (e.message or '')[:200])}")
        if e.code == 404:
            try:
                names = [m.name.removeprefix("models/") for m in client.models.list()
                         if "flash" in m.name and "generateContent" in (m.supported_actions or [])]
                print("  Flash models your key can use: " + ", ".join(names[:12]))
                print("  Put one of them in backend/.env as CW_GEMINI_MODEL=...")
            except errors.APIError:
                pass
        return False
    except Exception as e:
        print(f"Gemini model {config.GEMINI_MODEL}: FAILED, {type(e).__name__} (network?)")
        return False


def check_ai() -> bool:
    if config.LLM_PROVIDER == "none":
        print("AI: no GEMINI_API_KEY or ANTHROPIC_API_KEY set; using rule-based text (fine for the demo)")
        return True
    print(f"AI provider: {config.LLM_PROVIDER}")
    return check_gemini() if config.LLM_PROVIDER == "gemini" else check_claude()


def check_claude() -> bool:
    import anthropic
    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
    ok = True
    for role, model in (("fast", config.FAST_MODEL), ("writer", config.WRITER_MODEL)):
        try:
            resp = client.messages.create(model=model, max_tokens=200,
                                          messages=[{"role": "user", "content": "Reply with the word ready."}])
            text = next((b.text for b in resp.content if b.type == "text"), "").strip()
            print(f"Claude {role} model {model}: OK ({text[:40]!r})")
        except anthropic.AuthenticationError:
            print(f"Claude {role} model {model}: FAILED, the API key was rejected")
            ok = False
        except anthropic.NotFoundError:
            print(f"Claude {role} model {model}: FAILED, model not available to this key")
            ok = False
        except anthropic.APIStatusError as e:
            print(f"Claude {role} model {model}: FAILED, API error {e.status_code}: {e.message[:200]}")
            ok = False
        except anthropic.APIConnectionError:
            print(f"Claude {role} model {model}: FAILED, could not reach the API (network?)")
            ok = False
    return ok


if __name__ == "__main__":
    results = [check_database(), check_ai()]
    print("All good." if all(results) else "Fix the items marked FAILED, then run this again.")
