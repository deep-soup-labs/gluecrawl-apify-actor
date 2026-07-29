from __future__ import annotations

from apify import Actor
from pydantic import ValidationError

from gluecrawl_actor.service import ActorFailure, ActorInput, run_actor


async def main() -> None:
    async with Actor:
        raw_input = await Actor.get_input() or {}
        try:
            request = ActorInput.model_validate(raw_input)
            async def progress(message: str) -> None:
                Actor.log.info("%s", message)
                await Actor.set_status_message(message)

            await run_actor(
                request,
                Actor.push_data,
                progress,
            )
        except (ActorFailure, ValidationError) as exc:
            Actor.log.error("%s", exc)
            raise RuntimeError(str(exc)) from exc


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
