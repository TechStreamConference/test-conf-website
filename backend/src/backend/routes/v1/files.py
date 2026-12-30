import asyncio
from typing import Final

from fastapi import APIRouter
from fastapi import status
from fastapi.responses import FileResponse

from backend.files import find_public_file
from backend.models.responses import FileNotFoundResponseV1
from backend.utils import create_http_exception

ROUTER = APIRouter()


@ROUTER.get(
    "/files/{name}",
    summary="Get a file",
    description=(
        "Retrieve an image, a video, captions or a press kit. Other responses contain the addresses of the files. "
        + "A file never changes, so clients can cache it forever."
    ),
    status_code=status.HTTP_200_OK,
    response_class=FileResponse,
    responses={
        status.HTTP_404_NOT_FOUND: {"model": FileNotFoundResponseV1},
    },
    operation_id="get file v1",
)
async def get_file(name: str) -> FileResponse:
    file: Final = await asyncio.to_thread(find_public_file, name)
    if file is None:
        raise create_http_exception(status.HTTP_404_NOT_FOUND, FileNotFoundResponseV1())
    return FileResponse(
        file.path,
        media_type=file.media_type,
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            # Browsers must not guess another type from the content.
            "X-Content-Type-Options": "nosniff",
        },
    )
