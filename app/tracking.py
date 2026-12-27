from time import monotonic, time
from typing import Annotated

from anyio import sleep
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import db
from app.accounts import authenticate_token, bearer
from app.checkout import _order_view, _owned_order
from app.streams import SSE_HEADERS, event

router = APIRouter(tags=["tracking"])


@router.get("/orders/{order_id}/events")
async def order_events(
    order_id: str,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
):
    if credentials is None:
        raise HTTPException(401, "Sign in to track an order.")

    def current():
        with Session(db.engine) as session:
            auth = authenticate_token(session, credentials.credentials)
            return _order_view(_owned_order(session, order_id, auth.user_id), int(time()))

    first = await run_in_threadpool(current)

    async def updates():
        order = first
        last_status = None
        deadline = monotonic() + 25
        while True:
            if order.status != last_status:
                yield event("order", order.model_dump(mode="json"))
                last_status = order.status
            if order.status.value in {"DELIVERED", "CANCELLED"} or monotonic() >= deadline:
                return
            await sleep(1)
            try:
                order = await run_in_threadpool(current)
            except HTTPException as error:
                yield event("error", {"status": error.status_code, "message": str(error.detail)})
                return

    return StreamingResponse(updates(), media_type="text/event-stream", headers=SSE_HEADERS)
