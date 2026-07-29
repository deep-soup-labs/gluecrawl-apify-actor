from __future__ import annotations

from apify import Actor
from pydantic import ValidationError

from gluecrawl_actor.service import ActorFailure, ActorInput, run_extraction


async def main() -> None:
    async with Actor:
        raw_input = await Actor.get_input() or {}
        try:
            request = ActorInput.model_validate(raw_input)
            environment = Actor.get_env()
            await run_extraction(
                request,
                Actor.push_data,
                Actor.set_status_message,
                deadline=environment.get("timeout_at"),
            )
        except (ActorFailure, ValidationError) as exc:
            Actor.log.error("%s", exc)
            raise RuntimeError(str(exc)) from exc


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
