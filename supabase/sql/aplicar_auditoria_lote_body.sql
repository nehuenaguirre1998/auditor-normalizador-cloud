-- Cuerpo de la función public.aplicar_auditoria_lote(p_items jsonb).
-- En Supabase, conservar la firma/configuración existente y reemplazar SOLO el cuerpo.
-- La condición auditado IS FALSE protege filas ya auditadas, incluso ante ejecuciones
-- repetidas o dos ejecuciones concurrentes.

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