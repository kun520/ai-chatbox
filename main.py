import uvicorn

from config import settings

if __name__ == "__main__":
    # Read host/port from settings so values in .env are actually honoured.
    uvicorn.run("core.api:app", host=settings.app_host, port=settings.app_port, reload=False)
