-- Papel so de leitura para consumidores (Power BI, Planilha de Gestao, MCP).
-- A senha entra depois por ALTER ROLE, com o valor do .env; aqui so o papel.
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'dw_leitura') THEN
    CREATE ROLE dw_leitura LOGIN;
  END IF;
END $$;
