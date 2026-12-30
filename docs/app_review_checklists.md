# Checklist de Autorización y App Review — Redes Sociales (2026)

> Guía operativa para preparar en paralelo las solicitudes de **Fase 2** antes de conectar cuentas reales en Fase 4.
> **Ninguna cuenta está conectada aún.**

## 1. Meta (Instagram + Facebook Pages — misma App)
- [ ] Crear cuenta profesional de **Instagram Business o Creator** y **Página de Facebook** (no perfil personal).
- [ ] Completar verificación comercial (*Business Verification*) en Meta Business Suite.
- [ ] Solicitar permisos en una única Meta App:
  - Instagram: `instagram_basic`, `instagram_content_publish`, `instagram_manage_insights`.
  - Facebook Pages: `pages_manage_posts`, `pages_read_engagement`, `pages_show_list`, `publish_video`, `business_management` (si System User).
- [ ] Grabar vídeo screencast del panel editorial mostrando flujo humano de aprobación y publicación de prueba.
- [ ] Configurar URL pública de Política de Privacidad y contacto de eliminación de datos.
- **Límite operativo:** 100 publicaciones API / 24 h móviles en Instagram.

## 2. TikTok Content Posting API (Auditoría obligatoria)
- [ ] Crear cuenta TikTok y registrar app en TikTok for Developers.
- [ ] Solicitar scopes: `user.info.basic`, `video.publish` (Direct Post) o `video.upload` (borradores).
- [ ] **Checklist estricto de UX exigido por la auditoría TikTok:**
  - [ ] Llamar siempre a `Query Creator Info` antes de inicializar el envío.
  - [ ] **Sin valor de privacidad por defecto** (selección manual del usuario).
  - [ ] Mostrar opciones devueltas por `privacy_level_options`.
  - [ ] Interruptor explícito de divulgación comercial (*branded/commercial content*).
  - [ ] Declaración de consentimiento visible antes del botón publicar y vista previa del vídeo.
- **Contingencia mientras se audita:** las apps no auditadas solo publican como `SELF_ONLY` (privado) y máx. 5 cuentas/24 h. Usar modo borrador (`video.upload`) + publicación rápida desde la app móvil.

## 3. YouTube Data API v3 + Analytics API
- [ ] Crear proyecto Google Cloud (sin necesidad de facturación para cuota estándar).
- [ ] Habilitar `YouTube Data API v3` y `YouTube Analytics API`.
- [ ] Scopes OAuth: `youtube.upload`, `youtube.readonly`, `yt-analytics.readonly`.
- [ ] **Crucial:** pasar pantalla de consentimiento OAuth de *Testing* a **Producción** (en *Testing* los *refresh tokens* caducan a los 7 días).
- **Cuota por defecto (oct 2026):** 100 `videos.insert`/día, 100 `search.list`/día, 10.000 unidades/día resto.

## 4. LinkedIn Community Management API (Página de Empresa)
- [ ] Confirmar **entidad legal registrada** (correos personales son rechazados).
- [ ] Verificar correo corporativo, dirección legal, sitio web y política de privacidad.
- [ ] Crear una **Developer App nueva y exclusiva** (sin otros productos API adjuntos; si la rechazan, hay que crear una nueva).
- [ ] Confirmar verificación por un *Super Admin* de la Página de Empresa.
- [ ] **Fecha límite técnica:** apuntar a **Marketing Version `>= 202611`** (`202601` se retira el **15 de enero de 2027**).
- **Contingencia sin sociedad constituida:** usar *Share on LinkedIn* personal o publicación manual asistida desde el panel.

## 5. X API v2 (Pay-per-use)
- [ ] Dar de alta cuenta Developer y cargar saldo prepago inicial acotado (ej. `$10`).
- [ ] Scopes OAuth 2.0 PKCE: `tweet.write`, `tweet.read`, `users.read`, `offline.access`.
- [ ] Activar política anti-enlaces masivos (`should_include_link_in_x_main_post = false`): `$0,015`/post sin enlace frente a `$0,20`/post con enlace (dic 2026).
