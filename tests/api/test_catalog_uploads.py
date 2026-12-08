import pytest

from app.core.config import settings
from app.providers.storage.base import set_storage

P, U = "/api/v1/products", "/api/v1/uploads"
BASE = "https://cdn.example.com"

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 64


def product(**kw):
    return {"sku": "SKU-1", "title": "Blue Shirt", "category": "Apparel", "price": "10.00", "currency": "USD",
            "product_url": "https://shop.example.com/x", **kw}


def make(client, h, **kw):
    r = client.post(P, headers=h, json=product(**kw))
    assert r.status_code == 201, r.text
    return r.json()


def seed(client, h):
    rows = [
        ("A1", "banana", "Fruit", "30.00", "40.00", True),   # 25%
        ("A2", "Apple", "Fruit", "10.00", None, False),      # none
        ("A3", "cherry", "fruit", "20.00", "40.00", True),   # 50%
        ("A4", "Date", "Nuts", "20.00", "25.00", True),      # 20%
        ("A5", "elder", "Nuts", "5.00", "5.00", False),      # equal MRP: no discount
    ]
    for sku, title, cat, price, mrp, stock in rows:
        make(client, h, sku=sku, title=title, category=cat, price=price, original_price=mrp, in_stock=stock)


def titles(r):
    assert r.status_code == 200, r.text
    return [i["title"] for i in r.json()["items"]]


def test_original_price_and_discount_percent(client, workspace_team):
    ed = workspace_team["editor"].headers_ws
    p = make(client, ed, price="75.00", original_price="100.00")
    assert p["original_price"] == "100.00" and p["discount_percent"] == 25.0
    p2 = make(client, ed, sku="B", original_price=None)
    assert p2["original_price"] is None and p2["discount_percent"] is None
    assert make(client, ed, sku="C", price="10.00", original_price="10.00")["discount_percent"] is None
    assert make(client, ed, sku="D", price="2.00", original_price="3.00")["discount_percent"] == 33.33
    assert client.post(P, headers=ed, json=product(sku="E", original_price="5.00")).status_code == 422  # below price
    r = client.patch(f"{P}/{p['id']}", headers=ed, json={"original_price": "50.00"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_PRICE"
    r = client.patch(f"{P}/{p['id']}", headers=ed, json={"price": "80.00", "original_price": "160.00"})
    assert r.json()["discount_percent"] == 50.0
    assert client.patch(f"{P}/{p['id']}", headers=ed, json={"original_price": None}).json()["discount_percent"] is None


def test_sorting_and_price_filters(client, workspace_team):
    ed = workspace_team["editor"].headers_ws
    seed(client, ed)
    g = lambda **q: client.get(P, headers=ed, params=q)  # noqa: E731
    assert titles(g()) == ["elder", "Date", "cherry", "Apple", "banana"]  # newest first
    assert titles(g(sort="price_asc"))[0] == "elder" and titles(g(sort="price_desc"))[-1] == "elder"
    prices = [i["price"] for i in g(sort="price_asc").json()["items"]]
    assert prices == sorted(prices, key=float)
    assert [float(x) for x in [i["price"] for i in g(sort="price_desc").json()["items"]]] == [30, 20, 20, 10, 5]
    assert titles(g(sort="discount_desc"))[:3] == ["cherry", "banana", "Date"]
    assert titles(g(sort="name_asc")) == ["Apple", "banana", "cherry", "Date", "elder"]  # case-insensitive
    assert sorted(titles(g(min_price="10", max_price="20"))) == ["Apple", "Date", "cherry"]
    assert sorted(titles(g(min_price="20.00"))) == ["Date", "banana", "cherry"]
    assert titles(g(max_price="5")) == ["elder"]
    assert g(min_price="30", max_price="10").status_code == 422
    assert g(min_price="-1").status_code == 422
    assert g(sort="random").status_code == 422
    # filters combine with sort
    assert titles(g(category="fruit", sort="discount_desc")) == ["cherry", "banana", "Apple"]


@pytest.mark.parametrize("sort", ["newest", "price_asc", "price_desc", "discount_desc", "name_asc"])
def test_sorted_pagination_walks_every_item_once(client, workspace_team, sort):
    ed = workspace_team["editor"].headers_ws
    seed(client, ed)
    full = titles(client.get(P, headers=ed, params={"sort": sort, "limit": 100}))
    seen, cursor = [], None
    for _ in range(10):
        params = {"sort": sort, "limit": 2, **({"cursor": cursor} if cursor else {})}
        r = client.get(P, headers=ed, params=params)
        seen += titles(r)
        cursor = r.json()["next_cursor"]
        if not cursor:
            break
    assert seen == full and len(seen) == 5


def test_cursor_is_bound_to_its_sort(client, workspace_team):
    ed = workspace_team["editor"].headers_ws
    seed(client, ed)
    cur = client.get(P, headers=ed, params={"sort": "price_asc", "limit": 1}).json()["next_cursor"]
    r = client.get(P, headers=ed, params={"sort": "name_asc", "cursor": cur})
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_CURSOR"
    assert client.get(P, headers=ed, params={"sort": "price_asc", "cursor": "garbage"}).status_code == 422


def test_summary_counts_by_category_and_isolation(client, workspace_team):
    t = workspace_team
    ed, v, out = t["editor"].headers_ws, t["viewer"].headers_ws, t["outsider"].headers_ws
    assert client.get(f"{P}/summary", headers=v).json() == {"total_products": 0, "in_stock": 0, "out_of_stock": 0,
                                                            "categories": []}
    seed(client, ed)
    make(client, out, sku="Z", category="Other")
    s = client.get(f"{P}/summary", headers=v).json()
    assert s["total_products"] == 5 and s["in_stock"] == 3 and s["out_of_stock"] == 2
    cats = {c["category"].lower(): c for c in s["categories"]}
    assert cats["fruit"]["total"] == 3 and cats["fruit"]["in_stock"] == 2  # 'Fruit' and 'fruit' merge
    assert cats["nuts"] == {"category": "Nuts", "total": 2, "in_stock": 1}
    assert "other" not in cats
    assert client.get(f"{P}/summary").status_code == 401


# --- uploads ---

class FakeStorage:
    def __init__(self, fail=False):
        self.objects, self.fail = {}, fail

    def put(self, key, data, content_type):
        if self.fail:
            raise RuntimeError("boom secret-token")
        self.objects[key] = (data, content_type)


@pytest.fixture()
def storage(monkeypatch):
    fake = FakeStorage()
    set_storage(fake)
    monkeypatch.setattr(settings, "storage_public_base_url", BASE)
    yield fake
    set_storage(None)


def up(client, h, data, name="a.webp", ctype="image/webp"):
    return client.post(U, headers=h, files={"file": (name, data, ctype)})


def test_upload_images_and_workspace_scoped_key(client, workspace_team, storage):
    t = workspace_team
    ed = t["editor"].headers_ws
    for data, mime, ext in ((JPEG, "image/jpeg", "jpg"), (PNG, "image/png", "png"), (WEBP, "image/webp", "webp")):
        r = up(client, ed, data, "whatever.bin", "application/octet-stream")  # client type is ignored
        assert r.status_code == 201, r.text
        b = r.json()
        assert b["mime_type"] == mime and b["size_bytes"] == len(data)
        assert b["url"].startswith(f"{BASE}/{t['owner'].workspace_id}/") and b["url"].endswith(f".{ext}")
        key = b["url"][len(BASE) + 1:]
        assert storage.objects[key] == (data, mime)


def test_upload_rejections(client, workspace_team, storage, monkeypatch):
    t = workspace_team
    ed, v = t["editor"].headers_ws, t["viewer"].headers_ws
    assert up(client, v, JPEG).status_code == 403
    assert client.post(U, files={"file": ("a.jpg", JPEG, "image/jpeg")}).status_code == 401
    assert up(client, ed, b"<svg onload=alert(1)></svg>", "a.svg", "image/svg+xml").status_code == 415
    assert up(client, ed, b"GIF89a" + b"\x00" * 20, "a.gif", "image/gif").status_code == 415
    assert up(client, ed, b"<html>", "a.jpg", "image/jpeg").status_code == 415  # extension/type spoofing
    assert up(client, ed, b"", "a.jpg", "image/jpeg").status_code == 422
    assert client.post(U, headers=ed, data={"x": "y"}).status_code == 422  # no file
    monkeypatch.setattr(settings, "media_max_bytes", 100)
    r = up(client, ed, JPEG + b"\x00" * 100)
    assert r.status_code == 413 and r.json()["error"]["code"] == "FILE_TOO_LARGE"
    assert not storage.objects


def test_upload_storage_not_configured_and_failure(client, workspace_team, monkeypatch):
    ed = workspace_team["editor"].headers_ws
    r = up(client, ed, JPEG)  # default: no backend configured for the test env's local dir -> no public URL
    assert r.status_code == 503 and r.json()["error"]["code"] == "STORAGE_NOT_CONFIGURED"
    set_storage(FakeStorage(fail=True))
    monkeypatch.setattr(settings, "storage_public_base_url", BASE)
    try:
        r = up(client, ed, JPEG)
        assert r.status_code == 502 and r.json()["error"]["code"] == "STORAGE_ERROR"
        assert "secret-token" not in r.text
    finally:
        set_storage(None)


def test_brand_logo_url_resolved(client, workspace_team, storage):
    t = workspace_team
    adm, ed, out = t["admin"].headers_ws, t["editor"].headers_ws, t["outsider"].headers_ws
    asset = up(client, adm, PNG).json()
    r = client.put("/api/v1/brand-profile", headers=adm, json={"logo_asset_id": asset["id"]})
    assert r.status_code == 200 and r.json()["logo_url"] == asset["url"] and r.json()["logo_asset_id"] == asset["id"]
    assert client.get("/api/v1/brand-profile", headers=ed).json()["logo_url"] == asset["url"]
    r = client.put("/api/v1/brand-profile", headers=adm, json={})
    assert r.json()["logo_url"] is None
    # another workspace's asset cannot be used as a logo
    other = up(client, out, JPEG).json()
    assert client.put("/api/v1/brand-profile", headers=adm, json={"logo_asset_id": other["id"]}).status_code == 404
