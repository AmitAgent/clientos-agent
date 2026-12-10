"""Send one prompt through the configured LLM provider and print the reply and usage.

make llm-smoke                         # provider from LLM_PROVIDER (fake by default)
make llm-smoke p=groq                  # one real Groq call on the fast tier
make llm-smoke p=groq tier=smart q="Name three uses of AI in a school office."
"""

import argparse
import asyncio
import sys

from app.core.config import get_settings
from app.integrations.llm import LLMError, Message, get_llm_client


async def run(args: argparse.Namespace) -> int:
    settings = get_settings()
    try:
        client = get_llm_client(settings, args.provider or None)
        reply = await client.generate(
            [Message.system("Answer in at most two sentences."), Message.user(args.prompt)],
            tier=args.tier,
            max_tokens=args.max_tokens,
        )
    except LLMError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    cost = "unknown" if reply.cost_usd is None else f"~${reply.cost_usd:.6f}"
    print(reply.text or "(empty reply)")
    print(
        f"\nprovider={reply.provider} model={reply.model} tier={reply.tier} "
        f"input={reply.usage.input_tokens} output={reply.usage.output_tokens} cost={cost} "
        f"finish={reply.finish_reason} attempts={reply.attempts} latency={reply.latency_ms}ms"
    )
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", default="")
    parser.add_argument("--tier", choices=["fast", "smart"], default="fast")
    parser.add_argument("--max-tokens", type=int, default=512)
    parser.add_argument("--prompt", default="In one sentence, what does a CRM do?")
    sys.exit(asyncio.run(run(parser.parse_args())))


if __name__ == "__main__":
    main()
