"""Conexões e esquema do MCP no DW.

Schema `governanca` (fora do alcance do dw_leitura: o claudemetadata.conceder_leitura pula governanca e claudebyte):
  papeis              quem tem acesso e com que papel (leitor | admin): a fonte de verdade do acesso ao Meka DW
  historico_papeis    cada concessão e revogação, só inclusão
  auditoria           cada chamada MCP e cada login de consentimento, só inclusão
  oauth_clientes / oauth_codigos / oauth_tokens   o servidor de autorização (tokens em sha256)
As tabelas só de inclusão têm gatilho que recusa UPDATE e DELETE (diretriz 37).
"""
from __future__ import annotations

import logging

import psycopg
from psycopg.rows import dict_row

import config

log = logging.getLogger("mcp.banco")

ESQUEMA = """
create schema if not exists governanca;
revoke all on schema governanca from public;

create table if not exists governanca.papeis (
  email         text primary key check (email = lower(email)),
  papel         text not null check (papel in ('leitor', 'gestao', 'elevado', 'admin')),
  validador     boolean not null default false,  -- validador_gestao: pode aprovar propostas quando a config permitir
  equipes       text[] not null default '{}',    -- dataops, ciberseguranca: espelhadas em grupos do Meka Gateway
  concedido_por text not null,
  concedido_em  timestamptz not null default now(),
  motivo        text not null default ''
);

create table if not exists governanca.historico_papeis (
  id        bigserial primary key,
  em        timestamptz not null default now(),
  email     text not null,
  antes     text,
  depois    text,
  por       text not null,
  motivo    text not null default ''
);

create table if not exists governanca.auditoria (
  id          bigserial primary key,
  em          timestamptz not null default now(),
  email       text not null,
  ferramenta  text not null,
  argumentos  jsonb not null default '{}'::jsonb,
  desfecho    text not null check (desfecho in ('ok', 'recusa', 'erro')),
  detalhe     text not null default '',
  duracao_ms  integer
);
create index if not exists auditoria_em on governanca.auditoria (em desc);
create index if not exists auditoria_email on governanca.auditoria (email, em desc);

create or replace function governanca.so_inclusao() returns trigger language plpgsql as $$
begin
  raise exception 'governanca.%: trilha só de inclusão', tg_table_name;
end $$;
drop trigger if exists so_inclusao on governanca.historico_papeis;
create trigger so_inclusao before update or delete on governanca.historico_papeis
  for each row execute function governanca.so_inclusao();
drop trigger if exists so_inclusao on governanca.auditoria;
create trigger so_inclusao before update or delete on governanca.auditoria
  for each row execute function governanca.so_inclusao();

-- quem precisa de validação para contribuir com modelos dbt, e quem pode validar (sem código: admin_configurar_validacao)
create table if not exists governanca.validacao (
  papel            text primary key check (papel in ('gestao', 'elevado', 'admin')),
  exige_validacao  boolean not null,
  aprovadores      text[] not null,  -- papéis (admin, elevado, gestao) e/ou 'validador_gestao'
  mudado_por       text not null default 'padrao',
  mudado_em        timestamptz not null default now()
);
insert into governanca.validacao (papel, exige_validacao, aprovadores) values
  ('gestao', true, '{admin,elevado}'), ('elevado', false, '{admin,elevado}'), ('admin', false, '{admin,elevado}')
on conflict do nothing;

-- contribuições de modelos dbt: o registro do que entrou no projeto dbt da tauren e ainda precisa ir ao git
create table if not exists governanca.dbt_propostas (
  id            bigserial primary key,
  criada_em     timestamptz not null default now(),
  por           text not null,
  papel_autor   text not null,
  camada        text not null,
  dominio       text not null,
  nome          text not null,
  descricao     text not null default '',
  sql           text not null,
  yml           text not null default '',
  estado        text not null default 'testando'
                check (estado in ('testando', 'falhou', 'aguardando', 'aplicada', 'recusada', 'substituida')),
  exige_validacao boolean not null,
  resultado     text not null default '',
  linhas_teste  bigint,
  decidida_por  text,
  decidida_em   timestamptz,
  motivo        text not null default '',
  caminho       text,
  no_git        boolean not null default false,
  agiliza_numero text
);

-- número da solicitação do Agiliza que originou um cadastro (a solicitação é aberta pelo cliente, no Gateway)
create table if not exists governanca.agiliza_vinculos (
  tipo      text not null check (tipo in ('fonte', 'proposta_dbt', 'papel')),
  chave     text not null,
  numero    text not null,
  por       text not null,
  em        timestamptz not null default now(),
  primary key (tipo, chave, numero)
);

create table if not exists governanca.oauth_clientes (
  client_id     text primary key,
  nome          text not null default '',
  redirect_uris text[] not null,
  criado_em     timestamptz not null default now(),
  usado_em      timestamptz
);
create table if not exists governanca.oauth_codigos (
  codigo_hash    text primary key,
  client_id      text not null references governanca.oauth_clientes on delete cascade,
  email          text not null,
  redirect_uri   text not null,
  code_challenge text not null,
  escopo         text not null,
  expira_em      timestamptz not null,
  usado          boolean not null default false
);
create table if not exists governanca.oauth_tokens (
  id          bigserial primary key,
  tipo        text not null check (tipo in ('access', 'refresh')),
  token_hash  text not null unique,
  concessao   text not null,
  client_id   text not null references governanca.oauth_clientes on delete cascade,
  email       text not null,
  escopo      text not null,
  criado_em   timestamptz not null default now(),
  expira_em   timestamptz not null,
  revogado    boolean not null default false,
  usado_em    timestamptz
);
create index if not exists oauth_tokens_concessao on governanca.oauth_tokens (concessao);
"""


def dw():
    return psycopg.connect(config.DW_DSN, row_factory=dict_row, connect_timeout=10)


def leitura():
    return psycopg.connect(config.DW_LEITURA_DSN, row_factory=dict_row, connect_timeout=10)


def airflow_meta():
    return psycopg.connect(config.AIRFLOW_META_DSN, row_factory=dict_row, connect_timeout=10)


MIGRACOES = [
    "alter table governanca.papeis add column if not exists equipes text[] not null default '{}'",
    "alter table governanca.dbt_propostas add column if not exists agiliza_numero text",
]


def migrar() -> None:
    with dw() as c:
        c.execute(ESQUEMA)
        for m in MIGRACOES:
            c.execute(m)
        # o dw_leitura nunca enxerga a governança, mesmo se alguém conceder por engano
        if c.execute("select 1 from pg_roles where rolname = 'dw_leitura'").fetchone():
            c.execute("revoke all on schema governanca from dw_leitura")
            c.execute("revoke all on all tables in schema governanca from dw_leitura")
