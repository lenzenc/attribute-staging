import httpx


class SotClient:
    def __init__(self, base_url: str):
        self.http = httpx.Client(base_url=base_url, timeout=30)

    def supported(self) -> list[dict]:
        return self.http.get("/meta/supported-attributes").raise_for_status().json()

    def apply(self, records: list[dict], dry_run: bool = False) -> dict:
        body = {"records": records, "dry_run": dry_run}
        return self.http.post("/mgp/attribute-updates", json=body).raise_for_status().json()
