import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "tommy.app:create_app", factory=True, host="127.0.0.1", port=8010, proxy_headers=False
    )
