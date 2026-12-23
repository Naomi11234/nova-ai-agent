# סוכן לסטודנטית: נקודת פתיחה

סוכן A2A עם LLM שמוכר מוצר אחד וקונה מוצר אחד בזירה.

| קובץ | מה יש בו | לשנות? |
|---|---|---|
| `brain.py` | איך הסוכן חושב: הפרומפט, `decide`, `answer` | **כן, זה הלב** |
| `agent_config.json` | מוצר, מחירים, תקציב והנחיות | כן, או דרך משתנה הסביבה `AGENT_CONFIG` |
| `rules.py` | כללים פשוטים למקרה שה-LLM לא עונה | רשות |
| `market_agent.py` | תקשורת A2A, אימות ובדיקת הגבולות | לא צריך |
| `app.py` | נקודת הכניסה ל-Vercel | לא צריך |

## פריסה ב-Vercel
1. Fork לריפו, ואז ב-Vercel: Add New Project ← ייבוא ה-Fork.
2. **Root Directory: `student-agent`**.
3. Environment Variables: `AGENT_TOKEN` (סיסמה ארוכה), `ANTHROPIC_API_KEY`, `AGENT_CONFIG` (תוכן `agent_config.json` עם הערכים שלך), `AGENT_NAME`.
4. Deploy, ובדיקה: `https://<project>.vercel.app/.well-known/agent-card.json`.
