# AI & Medical Newsroom 24/7

Redacción digital autónoma 24/7 para investigar, verificar con rigor científico, producir contenido audiovisual y distribuir noticias de IA, medicina, IA aplicada a la salud e investigación biomédica.

> **Estado actual:** **Fase 0 confirmada en commit local (`f368f41`)** y **Fase 1 implementada y verificada en local** (conectores API/RSS *compliant* para las 19 fuentes configuradas, watch `ETag`/sitemap para Anthropic y GitHub Releases para Meta AI, verificadores deterministas HTTP/SSRF + Crossref + OpenAlex + PubMed con detección de retracciones, migración `003_ingestion_state.sql`, 3 workflows n8n exportados sin credenciales y política de **voz humana propia del propietario** sin TTS).
> No se ha ejecutado `git push` (pendiente confirmar visibilidad pública/privada), no se han creado recursos cloud de pago, no se han conectado cuentas sociales y `global_auto_publish_kill_switch` arranca **activo (`TRUE`)**.

## Estructura del repositorio

```text
.
├── config/
│   └── sources.yaml                # Catálogo de fuentes primarias API/RSS y señales de tendencia
├── infra/
│   ├── caddy/Caddyfile.example     # Proxy reverso TLS + cabeceras de seguridad
│   ├── postgres/init/
│   │   ├── 001_schema.sql          # Esquema con reglas duras de rigor, auditoría append-only y Kill Switch
│   │   └── 002_roles.sql           # Rol read-only para Performance Analyst
│   └── scripts/
│       ├── backup_pg.sh            # pg_dump cifrado opcional con age + retención
│       ├── restore_pg.sh           # Restauración verificada en BD destino
│       └── kill_switch.sh          # Control atómico PG + Redis (on/off/status)
├── n8n/workflows/                  # Exportaciones JSON versionadas (sin credenciales)
├── prompts/                        # Instrucciones v1.0 de los 11 roles lógicos
├── services/validator-api/         # Gatekeeper científico, anti-alucinación, anti-plagio y KillSwitchGuard
├── docker-compose.yml              # Perfil MVP 1-nodo (n8n Queue Mode + PG16 + Redis + validator-api + Uptime Kuma)
├── docker-compose.prod.yml         # Override Producción 2-nodos con límites de CPU/RAM
├── .env.example                    # Plantilla de variables sin secretos
└── .sops.yaml.example              # Plantilla SOPS + age
```

## Principios de seguridad y rigor integrados desde Fase 0

- **Doble índice desacoplado:** `viral_potential_score` y `scientific_reliability_score` son columnas y campos separados. Ninguna viralidad compensa evidencia insuficiente (`CHECK` en SQL + `gatekeeper.py`).
- **Bloqueo duro:** fuentes inaccesibles, artículos retractados, DOI/PMID no verificados, afirmaciones contradichas o fiabilidad `< 50` quedan bloqueados (`DISCARDED`).
- **Aprobación humana obligatoria:** todo contenido médico/biomédico/IA-salud con riesgo `MEDIUM` o `HIGH` exige `approved_by` humano (reforzado por constraint en PostgreSQL).
- **Kill Switch en tres capas:** `global_auto_publish_kill_switch = TRUE` por defecto en SQL, política en Redis y `KillSwitchGuard` *fail-closed* antes de publicar.
- **Anti-alucinación y anti-plagio:** `/v1/grounding/check` valida cifras (`%`, `n=`, `p=`, dosis) frente a `evidence_spans` y detecta solapamientos literales largos.
- **Cumplimiento EU AI Act Art. 50:** trazabilidad de media sintética y etiqueta de divulgación en `media_assets` y `publications`.
- **Rol de Claude Code:** entorno de ingeniería/mantenimiento sobre este repositorio; no es motor permanente de ejecución 24/7.

## Verificación local (sin recursos de pago)

```bash
# 1. Validar configuración de Docker Compose
docker compose -f docker-compose.yml config -q
docker compose -f docker-compose.yml -f docker-compose.prod.yml config -q

# 2. Validar sintaxis de scripts operativos
bash -n infra/scripts/backup_pg.sh infra/scripts/restore_pg.sh infra/scripts/kill_switch.sh

# 3. Tests y linter de validator-api
python3 -m venv services/validator-api/.venv
services/validator-api/.venv/bin/pip install -e "services/validator-api[dev]"
services/validator-api/.venv/bin/ruff check services/validator-api/app services/validator-api/tests
services/validator-api/.venv/bin/pytest -v services/validator-api
```

## Decisiones pendientes antes de subir a GitHub remoto o iniciar Fase 1 en cloud

1. Confirmar si mantener este repositorio público o pasarlo a **privado** antes de hacer `git push`.
2. Confirmar figura legal (particular / autónomo / sociedad) para LinkedIn Company API, verificación Meta e IVA.
3. Confirmar perfil objetivo (MVP Piloto 1 nodo vs. Producción 2 nodos).
4. Confirmar prioridad de redes sociales, idioma principal y voz TTS.
