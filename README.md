# AI & Medical Newsroom 24/7

Redacción digital autónoma 24/7 para investigar, verificar con rigor científico, producir contenido audiovisual con **voz humana propia**, distribuir en 6 redes sociales y analizar resultados en IA, medicina, IA aplicada a la salud e investigación biomédica.

> **Estado actual:** **Fases 0 a 5 + capa de persistencia profesional v1.0.0 completadas y verificadas** (incluyendo prueba real extremo a extremo sobre contenedores **PostgreSQL 16 + `pgvector`** y **Redis 7**, simulacro de `backup_pg.sh` + `restore_pg.sh`, bóveda **AES-256-GCM** para OAuth, cliente **Cloudflare R2** y logs JSON con `X-Trace-Id`).
> No se han creado recursos cloud de pago, no se han conectado cuentas sociales reales y `global_auto_publish_kill_switch` arranca **activo (`TRUE`)** por seguridad (*fail-closed*).

## Estructura del repositorio

```text
.
├── config/
│   ├── sources.yaml                     # 19 fuentes primarias API/RSS (incl. AEMPS, EMA, OMS, FDA, PubMed, arXiv, labs IA)
│   └── voice_policy.yaml                # Política voz humana propia (tts_enabled: false, -14 LUFS, faster-whisper)
├── docs/
│   ├── app_review_checklists.md         # Checklists de autorización 2026 (Meta, TikTok, YouTube, LinkedIn 202611, X)
│   └── cloud_deployment_runbook.md      # Guía paso a paso Hetzner UE + Cloudflare R2 + Shadow-to-Live + DR
├── infra/
│   ├── caddy/Caddyfile.example          # Reverse proxy TLS (n8n + panel editorial)
│   ├── postgres/init/
│   │   ├── 001_schema.sql               # Esquema PG16 + pgvector, constraints duros de rigor y auditoría append-only
│   │   ├── 002_roles.sql                # Rol read-only (newsroom_analyst_ro) para Performance Analyst
│   │   ├── 003_ingestion_state.sql      # Polling incremental (ETag/Last-Modified) y raw_candidates
│   │   └── 004_runtime_parity.sql       # Paridad runtime: voz humana, Shadow Mode, backoff/DLQ y métricas
│   └── scripts/
│       ├── backup_pg.sh                 # pg_dump cifrado opcional con age + subida R2 + retención 30 días
│       ├── restore_pg.sh                # Restauración verificada en BD de prueba DR
│       └── kill_switch.sh               # Control atómico PG + Redis (on/off/status)
├── n8n/workflows/                       # 9 workflows JSON exportados sin credenciales (01..08 + 99 DLQ/alertas)
├── prompts/                             # System prompts v1.0 de los 11 agentes lógicos
├── services/
│   ├── validator-api/                   # Core API v1.0.0: PostgreSQL 16 + Redis 7, AES-256-GCM vault, R2, JSON logs,
│   │                                    # /readyz, ingesta, verificadores DOI/PMID/SSRF, gatekeeper, grounding,
│   │                                    # content bundle, Shadow Mode publishers (6 redes), LLM router y analítica
│   ├── editorial-panel/                 # Panel Editorial (3 estados, Kill Switch <dialog>, toggles Tech/Med, audio humano)
│   └── media-worker/                    # Normalización voz humana -14 LUFS, SRT/VTT, carrusel SVG 4:5, FFmpeg y Remotion
├── docker-compose.yml                   # Perfil MVP 1-nodo (n8n Queue Mode + PG16 + Redis + Panel + Media + Uptime Kuma)
├── docker-compose.prod.yml              # Override Producción 2-nodos con límites de CPU/RAM
├── .env.example                         # Plantilla de variables sin secretos
└── .sops.yaml.example                   # Plantilla de cifrado SOPS + age
```

## Garantías de rigor, seguridad y cumplimiento implementadas

- **Índices estrictamente desacoplados:** `viral_potential_score` y `scientific_reliability_score` son independientes. Ninguna noticia viral con fiabilidad `< 50`, fuente inaccesible, DOI/PMID no verificado, afirmación contradicha o retracción puede aprobarse ni publicarse (reforzado en SQL y `gatekeeper.py`).
- **Aprobación humana obligatoria:** todo contenido médico, biomédico o de IA aplicada a la salud de riesgo `MEDIUM` o `HIGH` exige `approved_by` humano.
- **Kill Switch en 3 capas (*fail-closed*):** Panel Editorial (`<dialog>`), webhook móvil de Telegram (`/kill`, `/status`, `/resume`) y CLI (`infra/scripts/kill_switch.sh`), bloqueando cualquier publicación ante caída de Redis o PostgreSQL.
- **Voz humana propia y EU AI Act Art. 50:** `tts_enabled: false`; tu grabación de voz humana se sube validada por extensión/tamaño/SHA-256 (`eu_ai_act_synthetic_voice: false`) y el aviso de transparencia de IA se aplica solo cuando existan gráficos/imágenes sintéticas.
- **Shadow Mode, Idempotencia y DLQ:** el motor de publicación valida reglas de las 6 redes (incl. X `$0,015` vs `$0,20` con enlace, auditoría TikTok `SELF_ONLY`/borradores, LinkedIn `>= 202611`, cuotas YouTube/Instagram), evita dobles publicaciones mediante `idempotency_key` y separa errores transitorios (`429`/`5xx`) de permanentes (`401`/`403` → DLQ).
- **Analítica con guardrails:** almacena `NULL` (nunca `0` ficticio) cuando una API oficial no expone una métrica y bloquea cualquier modificación de políticas o umbrales científicos desde `Performance Analyst`.
- **Presupuesto LLM acotado:** `llm_router.py` enruta en 3 niveles (Tier 1/2/3), alerta al 80 %, detiene al 100 % y realiza *failover* automático entre proveedores.
- **Rol de Claude Code:** herramienta de desarrollo y mantenimiento sobre este repositorio, no motor permanente de ejecución 24/7.

## Verificación local completa (0 costes)

```bash
# 1. Validator API (Fases 0-5: rigor, ingesta, panel, content bundle, publishers, analytics, LLM router)
services/validator-api/.venv/bin/ruff check services/validator-api/app services/validator-api/tests
services/validator-api/.venv/bin/pytest -v services/validator-api

# 2. Media Worker (audio -14 LUFS, SRT/VTT, carrusel SVG 4:5, storyboard)
services/media-worker/.venv/bin/ruff check services/media-worker/app services/media-worker/tests
services/media-worker/.venv/bin/pytest -v services/media-worker

# 3. Frontend JS, Docker Compose, scripts y workflows n8n
node --check services/editorial-panel/public/app.js
docker compose -f docker-compose.yml --profile media config -q
docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile media config -q
bash -n infra/scripts/backup_pg.sh infra/scripts/restore_pg.sh infra/scripts/kill_switch.sh
jq empty n8n/workflows/*.json
```

## Cómo pasar a producción 24/7

1. Revisar y tramitar las autorizaciones sociales en [docs/app_review_checklists.md](docs/app_review_checklists.md).
2. Seguir [docs/cloud_deployment_runbook.md](docs/cloud_deployment_runbook.md) en tu VPS UE (Hetzner `CX33`) + Cloudflare R2 + Cloudflare Access MFA.
