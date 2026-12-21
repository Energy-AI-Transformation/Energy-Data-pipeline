-- DB2 energy_gis. Keep geometry and restricted KEPCO tables out of the MCP interface.
BEGIN;
SET LOCAL ROLE gis_owner;
CREATE OR REPLACE VIEW power_grid.mcp_power_lines AS
SELECT id, name, power_type, voltage, sido,
       round((ST_Length(geom::geography) / 1000.0)::numeric, 3) AS length_km
FROM power_grid.transmission_line;
GRANT SELECT ON power_grid.mcp_power_lines TO timeseries_fdw;
COMMIT;
