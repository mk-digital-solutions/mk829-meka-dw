-- =============================================================================
-- Dataset Padrão: Apontamentos Diários por Colaborador e Centro de Custo
-- Fonte: banco postgres @ 192.168.0.156 | schema: public
-- =============================================================================
--
-- Colunas produzidas:
--   dia             date     - data do apontamento (sem hora)
--   colaborador     text     - nome completo (membro.Nome)
--   setor           text     - empresa do colaborador (BANCO_COLABORADORES.EMPRESA)
--   segmento        text     - equipe/célula do colaborador (BANCO_COLABORADORES.EQUIPE)
--   horas_uteis     numeric  - horas trabalháveis naquele dia para aquele colaborador
--                              (0 se feriado integral, Carga/2 se meio-expediente,
--                               Carga da carga_horaria para o dia da semana caso contrário)
--   centro_custo    text     - projeto/CC do apontamento
--                              (apenas "MKxxx" para projetos MK; nome completo para demais)
--   horas_apontadas numeric  - SUM das horas apontadas naquele dia/colaborador/CC
--
-- Limitações conhecidas:
--   - ~40 colaboradores não possuem entrada correspondente em carga_horaria →
--     horas_uteis será 0 para eles (o match membro→cargo é feito por nome e pode falhar)
--   - Colaboradores não cadastrados em BANCO_COLABORADORES aparecem com setor/segmento = 'N/D'
-- =============================================================================

WITH

-- Cargo mais recente por membro.
-- Match por (primeiro nome + último sobrenome) contra o sufixo de cargo.Nome,
-- com fallback normalizando acentos via translate().
-- Em caso de múltiplos cargos históricos, usa o de maior Id (mais recente).
membro_cargo AS (
    SELECT DISTINCT ON (m."Id")
        m."Id"  AS membro_id,
        c."Id"  AS cargo_id
    FROM public.membro m
    JOIN public.cargo c ON (
        -- tentativa 1: match direto (preserva acentos)
        c."Nome" ILIKE
            '% ' || split_part(m."Nome", ' ', 1)
            || ' ' || split_part(m."Nome", ' ', -1) || '%'
        OR
        -- tentativa 2: normaliza acentos em ambos os lados
        translate(lower(c."Nome"),
                  'áàãâäéèêëíìîïóòõôöúùûüç',
                  'aaaaaeeeeiiiiooooouuuuc')
        LIKE '% ' ||
            translate(lower(split_part(m."Nome", ' ', 1)
                            || ' ' || split_part(m."Nome", ' ', -1)),
                      'áàãâäéèêëíìîïóòõôöúùûüç',
                      'aaaaaeeeeiiiiooooouuuuc')
            || '%'
    )
    ORDER BY m."Id", c."Id" DESC
),

-- Setor e segmento do colaborador a partir do cadastro de colaboradores.
-- EMPRESA → setor (ex: Mekatronik, Mk Digital, Mk Engenharia)
-- EQUIPE  → segmento (ex: AUTOMAÇÃO, INSTALACAO, INDUSTRIAL DEVOPS, ADM…)
membro_bc AS (
    SELECT DISTINCT ON ("NOME_FLOWUP")
        "NOME_FLOWUP" AS nome_flowup,
        "EMPRESA"     AS setor,
        "EQUIPE"      AS segmento
    FROM public."BANCO_COLABORADORES"
    WHERE "NOME_FLOWUP" IS NOT NULL
    ORDER BY "NOME_FLOWUP"
),

-- Apontamentos agregados por dia / colaborador / centro de custo.
-- O cargo_id e dia_semana são passados adiante para lookup de horas_uteis.
apontamentos AS (
    SELECT
        r."Dia"::date                              AS dia,
        m."Nome"                                   AS colaborador,
        COALESCE(bc.setor,    'N/D')               AS setor,
        COALESCE(bc.segmento, 'N/D')               AS segmento,
        -- Para projetos MK usa só o código (ex: MK785);
        -- para projetos internos "00 - …" ou outros mantém o nome completo.
        CASE
            WHEN p."Nome" ~ '^MK\d+' THEN split_part(p."Nome", ' ', 1)
            ELSE p."Nome"
        END                                        AS centro_custo,
        EXTRACT(DOW FROM r."Dia")::int             AS dia_semana,   -- 0=Dom … 6=Sáb
        mc.cargo_id,
        SUM(r."HorasTrabalhadas")                  AS horas_apontadas
    FROM  public.reportagem  r
    JOIN  public.membro      m   ON m."Id" = r."Membro_Id"
    JOIN  public.projeto     p   ON p."Id" = r."Projeto_Id"
    LEFT JOIN membro_bc      bc  ON bc.nome_flowup = m."Nome"
    LEFT JOIN membro_cargo   mc  ON mc.membro_id   = m."Id"
    GROUP BY
        r."Dia"::date,
        m."Nome",
        bc.setor,
        bc.segmento,
        CASE WHEN p."Nome" ~ '^MK\d+' THEN split_part(p."Nome", ' ', 1)
             ELSE p."Nome" END,
        EXTRACT(DOW FROM r."Dia")::int,
        mc.cargo_id
)

SELECT
    a.dia,
    a.colaborador,
    a.setor,
    a.segmento,
    CASE
        -- Feriado integral → 0 horas
        WHEN f."Id" IS NOT NULL AND NOT COALESCE(f."MeioExpediente", false)
            THEN 0
        -- Meio-expediente → metade da carga normal
        WHEN f."Id" IS NOT NULL AND f."MeioExpediente"
            THEN COALESCE(ch."Carga", 0) / 2.0
        -- Dia normal → carga prevista para esse dia da semana
        ELSE COALESCE(ch."Carga", 0)
    END::numeric                                   AS horas_uteis,
    a.centro_custo,
    a.horas_apontadas

FROM  apontamentos a

-- Horas trabalháveis do cargo para o dia da semana
LEFT JOIN public.carga_horaria ch
    ON  ch."Cargo_Id"  = a.cargo_id
    AND ch."DiaSemana" = a.dia_semana

-- Feriados (LATERAL garante no máximo 1 linha por data)
LEFT JOIN LATERAL (
    SELECT "Id", "MeioExpediente"
    FROM   public.feriado
    WHERE  "Dia"::date = a.dia
    LIMIT  1
) f ON true

ORDER BY a.dia DESC, a.colaborador, a.centro_custo;
