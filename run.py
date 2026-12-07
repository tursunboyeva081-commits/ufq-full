"""Single command start: API + auction scheduler + Telegram bot in ONE process (required: one process only)."""
import os

import uvicorn

if __name__ == "__main__":
    from ufq.config import Settings  # loads .env
    Settings()
    uvicorn.run("ufq.api:app_factory", factory=True,
                host=os.getenv("UFQ_HOST", "0.0.0.0"),
                port=int(os.getenv("PORT", os.getenv("UFQ_PORT", "8000"))),
                workers=1, log_level="info")
