# scripts/

Stand-alone helper scripts run by hand from a laptop or a bot. They are not imported by the Flask app and are not run on Render.

| Script | What it does |
|---|---|
| `route_map.py` | Imports the app and writes the route → file:line index plus duplicate-route table: `python scripts/route_map.py > docs/ROUTES.md`. |
| `percfect_site_upload.py` | Uploads bot-generated JPEGs to the percfectai.com preview grid. Reads credentials from a local keys file; never commit that file. |
