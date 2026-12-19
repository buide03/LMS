\getenv phoenix_password PHOENIX_POSTGRES_PASSWORD
SELECT pg_advisory_lock(hashtext('lms.phoenix.init'));

SELECT format('CREATE ROLE lms_phoenix LOGIN PASSWORD %L', :'phoenix_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'lms_phoenix')
\gexec

SELECT 'CREATE DATABASE phoenix OWNER lms_phoenix'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'phoenix')
\gexec
