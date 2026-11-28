-- FIFO estricto (CargoFlow, secciones 6 y 7 del master spec): orders.created_at pasa a NOT NULL.
-- El orden de la cola de Shipments pendientes es orders.created_at ASC (desempate shipments.id ASC)
-- y un valor nulo no tiene posicion en ella. Desde esta version FastAPI genera SIEMPRE created_at
-- dentro del punto de serializacion de la cola (backend/app/fifo.py); el modelo ya no tiene default.
-- `backend/create_tables.py` (Base.metadata.create_all) no altera tablas ya existentes, por eso esta
-- migracion se corre aparte, manualmente, una sola vez (despues de desplegar el codigo nuevo o antes:
-- el codigo nuevo siempre informa created_at, asi que el orden no importa).
--
-- Esta migracion NO reescribe fechas ni inventa datos. El guard de abajo aborta la transaccion SIN
-- modificar nada, con un mensaje claro, si:
--   * existen pedidos con created_at nulo (resolverlos es una decision manual, nunca automatica);
--   * la columna no es `timestamp without time zone` con precision 6: la garantia FIFO exige que
--     «maximo + 1 microsegundo» sea estrictamente mayor, y con menos precision se redondea.
--
-- Chequeo previo, solo lectura (equivale al guard; se puede correr antes). Conviene registrar ademas
-- el mayor created_at, el tipo/precision de la columna y la zona horaria de la base de datos:
--   SELECT count(*) FILTER (WHERE created_at IS NULL) AS nulos, max(created_at) AS mayor_created_at FROM orders;
--   SELECT data_type, datetime_precision FROM information_schema.columns
--    WHERE table_name = 'orders' AND column_name = 'created_at';
--   SHOW TimeZone;
--
-- Ejecutar con ON_ERROR_STOP para que psql se detenga ante el primer error:
--   psql -v ON_ERROR_STOP=1 -f backend/migrations/0003_orders_created_at_not_null.sql
--
-- Es idempotente: sobre una columna que ya es NOT NULL el guard pasa y el ALTER no cambia nada.

BEGIN;

DO $$
DECLARE
  col record;
  null_count bigint;
BEGIN
  IF to_regclass('orders') IS NULL THEN
    RAISE EXCEPTION 'Migracion 0003 abortada: no existe la tabla orders en el esquema actual (%)', current_schema();
  END IF;

  SELECT data_type, datetime_precision
    INTO col
    FROM information_schema.columns
   WHERE table_schema = current_schema()
     AND table_name = 'orders'
     AND column_name = 'created_at';
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Migracion 0003 abortada: orders no tiene la columna created_at';
  END IF;
  IF col.data_type <> 'timestamp without time zone' OR col.datetime_precision IS DISTINCT FROM 6 THEN
    RAISE EXCEPTION 'Migracion 0003 abortada: orders.created_at debe ser timestamp without time zone con precision 6 (encontrado: % con precision %); con menos precision "maximo + 1 microsegundo" se redondea y la garantia FIFO falla',
      col.data_type, col.datetime_precision;
  END IF;

  -- Sin escrituras entre el conteo y el ALTER: el ALTER igualmente falla si apareciera un nulo.
  LOCK TABLE orders IN ACCESS EXCLUSIVE MODE;

  SELECT count(*) INTO null_count FROM orders WHERE created_at IS NULL;
  IF null_count > 0 THEN
    RAISE EXCEPTION 'Migracion 0003 abortada: % pedido(s) con created_at nulo. No se reescriben fechas ni se inventan datos: revise esas filas (SELECT id FROM orders WHERE created_at IS NULL) y decida su tratamiento antes de repetir', null_count;
  END IF;
END
$$;

ALTER TABLE orders ALTER COLUMN created_at SET NOT NULL;

COMMIT;
