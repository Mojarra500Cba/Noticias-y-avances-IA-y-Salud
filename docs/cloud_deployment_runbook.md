# Runbook de Despliegue Cloud 24/7 (Hetzner UE + Cloudflare R2)

> Este runbook **no ejecuta ni crea recursos automáticamente**. Síguelo únicamente cuando decidas aprovisionar tu servidor 24/7 y conectar tus claves reales.

## 1. Requisitos previos (fuera del repositorio)
1. **Servidor UE (Hetzner Cloud, Alemania/Finlandia):**
   - **MVP Piloto:** 1 × `CX33` (4 vCPU, 8 GB RAM, 80 GB NVMe, Ubuntu 24.04) + Backups automáticos.
   - **Producción Recomendada:** 2 × `CX33` en red privada (Nodo A: orquestación + PostgreSQL + Panel; Nodo B: `media-worker` FFmpeg/Remotion).
2. **Dominio + DNS (Cloudflare):** registros `A`/`AAAA` para `n8n.<tu-dominio>` y `panel.<tu-dominio>`.
3. **Cloudflare Access (Zero Trust + MFA):** proteger ambos subdominios antes de abrir el puerto 443.
4. **Cloudflare R2:** crear dos buckets privados (`newsroom-media` y `newsroom-backups`).
5. **Claves `age` + `sops`:** generar tu par de claves localmente (`age-keygen -o ~/.config/sops/age/keys.txt`). Nunca subir la clave privada a Git.

## 2. Arranque en el VPS (con Kill Switch ACTIVO)
```bash
# 1. Instalar Docker Engine + Docker Compose plugin en Ubuntu 24.04
# 2. Clonar el repositorio
git clone https://github.com/Mojarra500Cba/Noticias-y-avances-IA-y-Salud.git
cd Noticias-y-avances-IA-y-Salud

# 3. Preparar .env desde plantilla (o descifrar con sops)
cp .env.example .env
# Rellenar contraseñas fuertes (openssl rand -hex 32) y dejar:
#   INITIAL_KILL_SWITCH_ACTIVE=true
#   VOICE_MODE=human_owner_recording

# 4. Levantar stack completo con perfil edge y media
docker compose --profile edge --profile media up -d --build
```

## 3. Verificación inmediata tras despliegue
```bash
# Estado de contenedores
docker compose ps

# Confirmar que el Kill Switch está ACTIVO (debe devolver active: true)
./infra/scripts/kill_switch.sh status

# Probar backup y restauración en BD de prueba (RTO < 30 min)
./infra/scripts/backup_pg.sh
./infra/scripts/restore_pg.sh ./backups/newsroom_*.dump newsroom_restore_test
```

## 4. Transición controlada a operación real
1. **Semana 1 — Shadow Mode (`shadow_mode=true`):** importar los workflows `n8n/workflows/01..99` en n8n (sin credenciales en Git), ejecutar ingestión y generación de piezas durante 7 días comprobando 0 alucinaciones numéricas y 0 alertas críticas sin atender.
2. **Semanas 2–3 — Piloto 100 % aprobación humana:** conectar solo las cuentas que ya hayan superado sus *App Reviews* (`docs/app_review_checklists.md`), mantener `tech_auto_publish_enabled=false` y `medical_auto_publish_enabled=false`, subir tu grabación de voz humana por pieza y aprobar manualmente desde el Panel Editorial.
3. **Semana 4+ — Auto-publicación selectiva solo Tecnología/IA:** tras 30 días consecutivos con `< 1 %` de errores y `0` incidentes científicos, puedes valorar activar `tech_auto_publish_enabled=true` (las publicaciones médicas de riesgo `MEDIUM`/`HIGH` permanecerán **siempre** bajo aprobación humana).

## 5. Respuesta ante incidentes (Kill Switch < 5 s)
- **Opción A (Panel Editorial):** botón rojo `DETENER TODO (Kill Switch)`.
- **Opción B (Móvil / Telegram):** enviar `/kill` desde tu `TELEGRAM_ADMIN_CHAT_ID`.
- **Opción C (SSH / CLI):** `./infra/scripts/kill_switch.sh on <tu_usuario>`.
