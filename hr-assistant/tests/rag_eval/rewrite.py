"""Ask the real Claude, once, how it would word the search for each evaluation question, and keep
the answers in queries.json so that the retrieval evaluation can be repeated without a key.

    uv run --frozen python -m tests.rag_eval.rewrite"""

import asyncio
import json
from pathlib import Path

from app.core.config import get_settings
from app.llm.provider import make_provider
from app.services.assistant import SEARCH_FIRST, SYSTEM_PROMPT
from app.tools import registry
from tests.rag_eval.questions import QUESTIONS

OUT = Path(__file__).parent / "queries.json"


async def main() -> None:
    provider = make_provider(get_settings())
    assert provider, "needs ANTHROPIC_API_KEY in .env"
    limit = asyncio.Semaphore(4)

    async def one(text: str) -> tuple[str, str]:
        async with limit:
            reply = await provider.create(
                SYSTEM_PROMPT + SEARCH_FIRST,
                [{"role": "user", "content": text}],
                registry.definitions(),
                30,
            )
        calls = [c for c in reply.tool_calls if c["name"] == registry.SEARCH]
        return text, calls[0]["input"]["query"] if calls else None

    texts = list(dict.fromkeys(q.text for q in QUESTIONS))
    queries = dict(await asyncio.gather(*(one(t) for t in texts)))
    OUT.write_text(json.dumps(queries, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    for text, query in queries.items():
        print(f"{text}  ->  {query}")


if __name__ == "__main__":
    asyncio.run(main())
