# Agiliza: os 4 tipos de Cybersegurança, prontos para colar

**Onde clicar:** menu (≡) > Configurações > Gerenciar Tipos de Solicitações > Novo Tipo de Solicitação > Setor/Segmento: **Cybersegurança** (segmento 42, Transformação Digital).

Em todos os quatro:

- **Responsáveis:** hugo.fonseca@mekatronik.com.br, guilherme.henrique@mekatronik.com.br, tiago@mekatronik.com.br (Tiago Cavalcanti), rafael.lira@mekatronik.com.br (Rafael Lira). Diretor não entra.
- **Tempo (SLA):** 72 (horas). O Agiliza conta horas corridas, por isso o piso é 72 h.
- **URL da Documentação:** em branco.
- **Instruções** e **Campos a Serem Preenchidos** são editores de texto: cole cada linha num parágrafo próprio, com o rótulo do campo em negrito. O HTML abaixo é a referência exata de cada um.

Para conferir depois de salvar: `agiliza__listar_tipos_de_solicitacao` com o segmento 42.

---

## 1. Meka Gateway: concessão de acesso a sistema ou ferramenta

**Descrição**

```
Meka Gateway: concessão de acesso a sistema ou ferramenta
```

**Instruções**

```html
<p>Use para pedir acesso a um sistema ou ferramenta no Meka Gateway (leitura ou escrita).</p>
<p>O acesso é concedido por grupo; informe o mínimo necessário e por quanto tempo.</p>
<p>Escrita em sistema financeiro ou de pessoas exige justificativa e aprovação do líder da área.</p>
```

**Campos a Serem Preenchidos**

```html
<p><strong>Pessoa (nome e e-mail):</strong> </p>
<p><strong>Sistema no gateway (ex.: dw, agiliza, flowup-app):</strong> </p>
<p><strong>Ferramentas ou nível (leitura, escrita, escrita completa):</strong> </p>
<p><strong>Motivo:</strong> </p>
<p><strong>Prazo (permanente ou até quando):</strong> </p>
<p><strong>Líder que aprovou:</strong> </p>
```

**Tempo:** 72

---

## 2. Meka Gateway: revogação de acesso

**Descrição**

```
Meka Gateway: revogação de acesso
```

**Instruções**

```html
<p>Use para retirar acesso de alguém no Meka Gateway (saída da empresa, troca de área, fim de projeto ou acesso indevido).</p>
<p>Acesso indevido ou suspeita de abuso: marque como urgente e avise a cibersegurança também por mensagem.</p>
```

**Campos a Serem Preenchidos**

```html
<p><strong>Pessoa (nome e e-mail):</strong> </p>
<p><strong>Sistema ou ferramentas:</strong> </p>
<p><strong>Motivo:</strong> </p>
<p><strong>A partir de quando:</strong> </p>
```

**Tempo:** 72

---

## 3. Meka Gateway: integração de novo sistema (MCP)

**Descrição**

```
Meka Gateway: integração de novo sistema (MCP)
```

**Instruções**

```html
<p>Use para ligar um sistema novo ao Meka Gateway como fonte MCP.</p>
<p>Siga o procedimento app-google-login-mcp-gateway: OAuth próprio com login Google, registro dinâmico aceitando só o gateway, ferramentas com permissão igual à da tela do sistema.</p>
<p>A cibersegurança revisa antes do cadastro do sistema e da liberação dos grupos.</p>
```

**Campos a Serem Preenchidos**

```html
<p><strong>Sistema (nome e endereço):</strong> </p>
<p><strong>Responsável técnico:</strong> </p>
<p><strong>Endereço do MCP:</strong> </p>
<p><strong>Escopos OAuth propostos:</strong> </p>
<p><strong>Ferramentas de escrita e destrutivas:</strong> </p>
<p><strong>Classe de dado mais sensível que o sistema expõe:</strong> </p>
<p><strong>Grupos propostos (quem lê, quem escreve):</strong> </p>
```

**Tempo:** 72

---

## 4. Meka DW: concessão ou mudança de papel

**Descrição**

```
Meka DW: concessão ou mudança de papel
```

**Instruções**

```html
<p>Use para pedir ou mudar o papel de alguém no Meka DW: admin, DataOps e cibersegurança, gestão ou leitor.</p>
<p>O papel vale para o site dw.mekatronik.com.br, o Airflow e as ferramentas dw do Meka Gateway.</p>
```

**Campos a Serem Preenchidos**

```html
<p><strong>Pessoa (nome e e-mail):</strong> </p>
<p><strong>Papel pedido (admin, DataOps e cibersegurança, gestão, leitor):</strong> </p>
<p><strong>Papel atual:</strong> </p>
<p><strong>Motivo:</strong> </p>
<p><strong>Prazo (permanente ou até quando):</strong> </p>
```

**Tempo:** 72

---

Depois de criados: o procedimento `pedir-autorizacao-no-agiliza` do Meka Gateway passa para a v4 com os identificadores reais e sem o desvio "abrir sem tipo", e a pendência E11 de [kb/10](../kb/10-pendencias.md) sai de lá e vira frase em [kb/11](../kb/11-migracao-nuvem.md).
