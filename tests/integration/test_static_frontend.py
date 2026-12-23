from __future__ import annotations

from pathlib import Path

import httpx2

from aggregato.config import load_config
from aggregato.main import _CONTENT_POLICY, create_app

TOKEN = "static-test-token"


async def test_spa_serves_assets_but_cannot_escape_its_root(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    static_dir = tmp_path / "static"
    assets = static_dir / "assets"
    assets.mkdir(parents=True)
    (static_dir / "index.html").write_text("<main>SPA</main>", encoding="utf-8")
    (assets / "app.js").write_text("asset", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside secret", encoding="utf-8")
    (static_dir / "escape.txt").symlink_to(outside)
    (assets / "escape.js").symlink_to(outside)

    config = load_config({"AGGREGATO_TOKEN": TOKEN, "AGGREGATO_DATA": str(data_dir)}).model_copy(
        update={"static_dir": static_dir}
    )
    app = create_app(config, run_migrations=False)
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {TOKEN}"},
        ) as client,
    ):
        asset = await client.get("/assets/app.js")
        spa_route = await client.get("/works/example")
        traversal = await client.get("/%2e%2e/outside.txt")
        symlink = await client.get("/escape.txt")
        asset_symlink = await client.get("/assets/escape.js")
        missing_api = await client.get("/api/v1/missing")
        missing_asset = await client.get("/assets/removed.js")
        reference = await client.get("/api/v1/docs")

    assert asset.status_code == 200 and asset.text == "asset"
    assert spa_route.status_code == 200 and "<main>SPA</main>" in spa_route.text
    assert traversal.status_code == 404
    assert symlink.status_code == 404
    assert asset_symlink.status_code == 404
    assert missing_api.status_code == 404
    assert all("outside secret" not in response.text for response in (traversal, symlink))

    # An asset is named after its content; the page that names it changes with every release.
    assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert spa_route.headers["cache-control"] == "no-cache"
    assert missing_asset.status_code == 404
    assert missing_asset.headers["cache-control"] == "no-cache"
    for response in (asset, spa_route, missing_api):
        assert "unsafe-inline" not in response.headers["content-security-policy"]
        assert "https:" not in response.headers["content-security-policy"]
    assert reference.status_code == 200
    assert (
        "script-src 'self' 'unsafe-inline' https:" in reference.headers["content-security-policy"]
    )


def test_nginx_sends_the_same_page_policy_as_the_api() -> None:
    """Compose serves the page from nginx, everything else serves it from the API."""
    nginx = (Path(__file__).parents[2] / "docker" / "nginx.conf").read_text(encoding="utf-8")
    assert f'Content-Security-Policy "{_CONTENT_POLICY.format(docs="")}"' in nginx
