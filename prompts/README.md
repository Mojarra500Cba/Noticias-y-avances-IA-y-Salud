# System Prompts Versionados (v1.0)

Cada archivo corresponde a un rol lógico del equipo multiagente. En MVP pueden agruparse en ejecución (`U1`–`U8`) según la arquitectura aprobada, manteniendo **independencia estricta** entre la auditoría científica (`fact_checker`, `scientific_reviewer`) y las funciones de tendencia o redacción.

| Rol | Archivo | Nivel de modelo recomendado (dic 2026) |
| :--- | :--- | :--- |
| Editorial Director | `editorial_director.md` | Reglas + Tier 2 |
| AI News Scout | `ai_news_scout.md` | Determinista + Tier 1 |
| Medical Research Scout | `medical_research_scout.md` | Determinista + Tier 1 |
| Trend Intelligence | `trend_intelligence.md` | Heurísticas SQL + Tier 1 |
| Fact Checker | `fact_checker.md` | Validadores API + Tier 3 |
| Scientific Reviewer | `scientific_reviewer.md` | Tier 3 (`temperature=0`) |
| Content Strategist | `content_strategist.md` | Tier 2 |
| Social Content Writer | `social_content_writer.md` | Tier 2 + `grounding/check` |
| Media Producer | `media_producer.md` | FFmpeg/Remotion + TTS/Imagen |
| Publisher | `publisher.md` | Código determinista (sin LLM) |
| Performance Analyst | `performance_analyst.md` | SQL/Python + Tier 1/2 |
