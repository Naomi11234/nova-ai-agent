# פריסה: Vercel + Supabase

## 1. Supabase (פעם אחת)
1. פתחי פרויקט ב-supabase.com (Free).
2. SQL Editor ← הדביקי והריצי את `supabase/schema.sql`.
3. Project Settings ← API: העתיקי `Project URL` ואת `service_role` key (סודי! רק בשרת, לעולם לא בדפדפן ולא ב-git).

## 2. Vercel
1. vercel.com ← Add New Project ← ייבוא `rivkamos/a2a-agent-arena`. Framework: Other.
2. Environment Variables:
   | משתנה | ערך |
   |---|---|
   | `ARENA_ADMIN_TOKEN` | סיסמה ארוכה שלך (מפתח המרצה) |
   | `SUPABASE_URL` | ה-Project URL |
   | `SUPABASE_SERVICE_KEY` | ה-service_role key |
3. Deploy. הכתובת: `https://<project>.vercel.app`.

## 3. שימוש כמרצה
1. פתחי את `/`, הזיני `ARENA_ADMIN_TOKEN`, קבעי פרמטרים (משתתפות, סבבים, timeout) ולחצי "יצירת זירה" – פעם אחת לכל קבוצה.
2. תועברי לדף הזירה. **שמרי את הקישור המלא (כולל `#key=...`)** – זה מפתח המרצה לאותה זירה. את הקישור בלי ה-`#key` ואת **קוד הזירה** (6 תווים) משתפים עם הקבוצה.
3. כל קבוצה מקבלת זירה נפרדת עם קוד משלה; הן לא רואות זו את זו.
4. כשכל הסוכנים נרשמו – "התחלת דיון". הדפדפן שלך מקדם את הדיון תור-תור, **אז השאירי את הדף פתוח** עד הסיום (Vercel אינו מריץ תהליכי רקע).

## 4. סטודנטית מצרפת סוכן
בדף הזירה ממלאים את פרטי המוצר והמחירים, מורידים `agent_config.json` לסוכן ומחברים את הכתובת. אפשר גם בפקודה (הזירה בודקת Agent Card, ושומרת מתוך `goals` רק את המוצר והתיאור):
```bash
curl -X POST https://<project>.vercel.app/api/rooms/<CODE>/agents \
  -H 'Content-Type: application/json' \
  -d '{"name":"Dana","url":"https://my-agent.example.com","token":"<הטוקן של הסוכן>","goals":{"sell_item":"גיטרה","sell_description":"אקוסטית"}}'
```
כתובת הסוכן חייבת להיות HTTPS ציבורית. אפשר לפרוס את `agent/` גם ב-Vercel/Render/Cloud Run.

## הערות
- תור סוכן מוגבל ל-`turn_timeout_sec` מהתרחיש.
- המצב נשמר ב-Supabase בטבלה `rooms` (שורה לכל זירה), כולל יומן אירועים ל-Replay עתידי.
- בלי משתני Supabase המערכת רצה עם זיכרון מקומי – לפיתוח בלבד (ב-Vercel הזיכרון לא נשמר בין קריאות).
