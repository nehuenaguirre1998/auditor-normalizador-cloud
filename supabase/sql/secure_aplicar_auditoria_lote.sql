-- Endurece public.aplicar_auditoria_lote(jsonb) en Supabase.
-- Ejecutar una vez desde el SQL Editor. No modifica datos de productos.
-- SECURITY DEFINER se conserva; search_path queda fijado a pg_catalog y
-- la invocación se limita explícitamente al rol service_role (además del owner).

BEGIN;

CREATE OR REPLACE FUNCTION public.aplicar_auditoria_lote(p_items jsonb)
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
  v_count INTEGER;
BEGIN
  UPDATE public.productos AS p
  SET
    marca_norm   = COALESCE(NULLIF(x.marca_norm, ''), p.marca_norm),
    norm_cat1    = COALESCE(NULLIF(x.norm_cat1, ''), p.norm_cat1),
    norm_cat2    = COALESCE(NULLIF(x.norm_cat2, ''), p.norm_cat2),
    presentacion = COALESCE(NULLIF(x.presentacion, ''), p.presentacion),
    unidad       = COALESCE(NULLIF(x.unidad, ''), p.unidad),
    auditado     = TRUE,
    auditado_at  = NOW()
  FROM jsonb_to_recordset(p_items) AS x(
    ean TEXT,
    marca_norm TEXT,
    norm_cat1 TEXT,
    norm_cat2 TEXT,
    presentacion TEXT,
    unidad TEXT
  )
  WHERE p.ean = x.ean
    AND p.auditado IS FALSE;

  GET DIAGNOSTICS v_count = ROW_COUNT;
  RETURN v_count;
END;
$function$;

REVOKE EXECUTE
ON FUNCTION public.aplicar_auditoria_lote(jsonb)
FROM PUBLIC;

GRANT EXECUTE
ON FUNCTION public.aplicar_auditoria_lote(jsonb)
TO service_role;

COMMIT;
