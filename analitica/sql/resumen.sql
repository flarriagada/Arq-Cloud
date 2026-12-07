-- Una fila por empresa y día. Las llaves entre dobles corchetes son parámetros
-- que validar y sustituir con operacion/consultar.py antes de ejecutar.
SELECT
    COUNT(*) AS llamadas,
    COUNT(CASE WHEN categoria = 'reclamo' THEN 1 END) AS reclamos,
    COUNT(CASE WHEN call_id = [[CALL_ID]] THEN 1 END) AS coincidencias_id,
    COUNT(CASE WHEN call_id = [[CALL_ID]] AND categoria = 'reclamo' THEN 1 END) AS reclamos_id
FROM [[TABLA]]
WHERE company_id = [[EMPRESA]] AND fecha = [[FECHA]]
