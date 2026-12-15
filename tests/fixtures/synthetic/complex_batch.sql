CREATE OR REPLACE PROCEDURE demo.rollup AS
  CURSOR sample_rows IS
    WITH pooled AS (
      SELECT p.bucket, p.amount FROM demo.positions p
      WHERE EXISTS (SELECT 1 FROM demo.terms t WHERE t.id = p.id)
    )
    SELECT bucket, SUM(amount) OVER (PARTITION BY bucket) FROM pooled;
BEGIN
  MERGE INTO demo.result r USING demo.staging s ON (r.id = s.id)
  WHEN MATCHED THEN UPDATE SET r.amount =
    CASE WHEN s.amount > 0 THEN DECODE(s.unit, 'U', s.amount, 0) ELSE 0 END;
  UPDATE demo.audit_log SET amount = 0;
  DELETE FROM demo.expired WHERE id IS NULL;
  INSERT INTO demo.audit_log (amount) SELECT amount FROM demo.staging;
  demo.audit_pkg.record_run();
  EXECUTE IMMEDIATE 'create global temporary table example_tmp (id number)';
  COMMIT;
EXCEPTION WHEN OTHERS THEN ROLLBACK;
END;
/
