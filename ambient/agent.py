import httpx
from mcp.server.fastmcp import FastMCP


def server(token):
    m = FastMCP("Ambient")

    def get(path, **params):
        response = httpx.get(
            "http://127.0.0.1:8765/api/v1/" + path,
            params=params,
            headers={"Authorization": "Bearer " + token},
            trust_env=False,
        )
        response.raise_for_status()
        return response.json()

    @m.tool()
    def list_sessions(offset: int = 0) -> list:
        return get("sessions", offset=offset)

    @m.tool()
    def search_transcripts(query: str, offset: int = 0) -> list:
        return get("sessions", q=query, offset=offset)

    @m.tool()
    def get_transcript(session: int) -> dict:
        return get(f"sessions/{session}")

    @m.tool()
    def get_passage(session: int, index: int) -> dict:
        p = get_transcript(session)["passages"][index]
        return dict(
            **p,
            versions=[
                j for j in get(f"sessions/{session}/raw") if j["asset"] == p["id"]
            ],
        )

    @m.tool()
    def get_annotations(session: int) -> list:
        return get_transcript(session)["annotations"]

    @m.tool()
    def get_tags(session: int) -> list:
        return get_transcript(session)["tags"]

    @m.tool()
    def list_speakers(session: int) -> list:
        return get_transcript(session)["speakers"]

    @m.tool()
    def get_status() -> dict:
        return get("status")

    @m.tool()
    def get_diagnostics() -> dict:
        return get_status()

    @m.tool()
    def get_documents(session: int) -> list:
        return get(f"sessions/{session}/documents")

    @m.tool()
    def get_summary(session: int) -> dict:
        return next((d for d in get_documents(session) if d["kind"] == "summary"), {})

    return m
