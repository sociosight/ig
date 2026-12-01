from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute


class ProviderAdminRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def safe_response(request: Request):
            try:
                response = await handle(request)
            except RequestValidationError:
                # FastAPI's default validation response includes the raw input.
                raise HTTPException(422, "Invalid provider settings request") from None
            response.headers["Cache-Control"] = "no-store"
            return response

        return safe_response
