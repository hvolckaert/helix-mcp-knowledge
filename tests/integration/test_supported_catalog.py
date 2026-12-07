from helix_mcp_knowledge.catalog.products import ProductCatalog
from helix_mcp_knowledge.cli.configure import available_official_versions
from helix_mcp_knowledge.sync.manifest import OfficialSourceManifest


def test_packaged_catalog_exposes_all_six_selectable_products(
    catalog_with_future_releases: OfficialSourceManifest,
) -> None:
    manifest = catalog_with_future_releases
    available = available_official_versions(manifest, ProductCatalog.from_manifest(manifest))

    assert set(available) == {
        "arsystem",
        "business_workflows",
        "cmdb",
        "digital_workplace",
        "discovery",
        "itsm",
    }
    assert available["discovery"] == ["current"]
    for product, versions in available.items():
        declared = {
            item.version
            for item in [*manifest.sources, *manifest.collections]
            if item.product == product
        }
        assert set(versions) == declared
        if product != "discovery":
            # Retain supported releases without imposing an upper version limit.
            assert {"26.1", "26.2", "26.3"} <= set(versions)
            assert versions == sorted(
                set(versions), key=lambda value: tuple(map(int, value.split("."))), reverse=True
            )
