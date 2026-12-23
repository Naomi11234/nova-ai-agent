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
1. פתחי את `/`, הזיני `ARENA_ADMIN_TOKEN`, קבעי משתתפות, סבבים ו-timeout, ולחצי "יצירת זירה". זירה אחת לכל קבוצה, מומלץ 4–6 סוכנים.
2. **שמרי את הקישור המלא (כולל `#key=...`)**. זה מפתח המרצה. לסטודנטיות שלחי את הקישור מכפתור "העתקת קישור לסטודנטיות".
3. כשכל הסוכנים מחוברים לחצי "התחלת דיון", והשאירי את הדף פתוח עד הסיום.

## 4. סטודנטית מחברת סוכן
בדף הזירה: שם סוכן, כתובת ו-`AGENT_TOKEN`. הזירה קוראת את כרטיס הסוכן ושולחת הודעת `ping`, ולכן כתובת או Token שגויים מתגלים מיד.

## הערות
- timeout ברירת מחדל: 45 שניות. בתור אחד הסוכן חושב, שולח לכולם ומחכה לתשובת המוכר.
- המצב נשמר ב-Supabase בטבלה `rooms`. בלי משתני Supabase הזירה רצה עם זיכרון מקומי, לפיתוח בלבד.
