from scripts.check_media import MAIN_SIZE, check_media, load_manifest


def test_media_assets_match_manifest():
    dimensions, total = check_media()
    assert dimensions["/static/media/fallback.svg"] == MAIN_SIZE
    assert total > 0


def test_demo_catalog_has_multiple_gallery_examples():
    listings = load_manifest()["listings"]
    listings_with_gallery = [listing for listing in listings.values() if listing["gallery"]]
    assert len(listings_with_gallery) >= 3
