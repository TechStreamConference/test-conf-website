import asyncio
from typing import Annotated
from typing import Final

from fastapi import APIRouter
from fastapi import Depends
from fastapi import Header
from fastapi import status
from fastapi.responses import FileResponse
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from backend.database import get_session
from backend.files import find_public_file
from backend.models.responses import FileNotFoundResponseV1
from backend.public_images import is_public_image
from backend.utils import create_http_exception

ROUTER = APIRouter()

# An image can stop being public, so browsers have to ask after an hour if they may still show it.
_IMAGE_CACHE_CONTROL = "public, max-age=3600"
_OTHER_CACHE_CONTROL = "public, max-age=31536000, immutable"


@ROUTER.get(
    "/files/{name}",
    summary="Get a file",
    description=(
        "Retrieve an image, a video, captions or a press kit. Other responses contain the addresses of the files. "
        + "An image is only found while something public shows it, so clients can cache it for one hour and have to "
        + "ask again afterwards. With `If-None-Match`, the response is 304 if the client has the image already. Other "
        + "files can be cached forever. A file never changes."
    ),
    status_code=status.HTTP_200_OK,
    response_class=FileResponse,
    responses={
        status.HTTP_404_NOT_FOUND: {"model": FileNotFoundResponseV1},
    },
    operation_id="get file v1",
)
async def get_file(
    # The database connection is returned before the file is sent, which can take long.
    session: Annotated[AsyncSession, Depends(get_session, scope="function")],
    name: str,
    if_none_match: Annotated[str | None, Header(include_in_schema=False)] = None,
) -> Response:
    file: Final = await asyncio.to_thread(find_public_file, name)
    if file is None or (file.image_id is not None and not await is_public_image(session, file.image_id)):
        raise create_http_exception(
            status.HTTP_404_NOT_FOUND,
            FileNotFoundResponseV1(),
            headers={"Cache-Control": "no-store"},
        )
    response: Final = FileResponse(
        file.path,
        media_type=file.media_type,
        headers={
            "Cache-Control": _OTHER_CACHE_CONTROL if file.image_id is None else _IMAGE_CACHE_CONTROL,
            # Browsers must not guess another type from the content.
            "X-Content-Type-Options": "nosniff",
        },
        stat_result=await asyncio.to_thread(file.path.stat),
    )
    if file.image_id is not None and if_none_match is not None and _matches(if_none_match, response.headers["ETag"]):
        return Response(
            status_code=status.HTTP_304_NOT_MODIFIED,
            headers={name: response.headers[name] for name in ("Cache-Control", "ETag")},
        )
    return response


def _matches(if_none_match: str, etag: str) -> bool:
    """Whether the header `If-None-Match` contains the version of the file that `etag` stands for."""
    candidates: Final = [candidate.strip().removeprefix("W/") for candidate in if_none_match.split(",")]
    return "*" in candidates or etag in candidates
