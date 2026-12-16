# Natural Earth basemap assets

Local Leaflet GeoJSON layers for EcoEvo JobBoards. No tile API keys.

## Files

| File | Source |
|------|--------|
| `land-110m.geojson` | `ne_110m_land.geojson` |
| `boundaries-110m.geojson` | `ne_110m_admin_0_boundary_lines_land.geojson` |
| `lakes-110m.geojson` | `ne_110m_lakes.geojson` (optional) |

## License

Natural Earth data is in the **public domain**.

> Made with Natural Earth. Free vector and raster map data @ naturalearthdata.com.

See: https://www.naturalearthdata.com/about/terms-of-use/

Source repository: https://github.com/nvkelso/natural-earth-vector

## Refresh

```bash
python scripts/prepare_geo.py
```
