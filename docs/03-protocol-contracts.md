# 3. חוזי תקשורת

הבסיס: A2A – Agent Card ב-`/.well-known/agent-card.json`, JSON-RPC 2.0, `message/send`, חלקי `data` עם `kind:"data"`.

## 3.1 Agent Card (מינימום)
```json
{"name":"Dana-Agent","protocolVersion":"0.3.0","version":"1.0","url":"https://dana.example/a2a",
 "capabilities":{"streaming":false},
 "skills":[{"id":"negotiate","name":"Negotiate","tags":["negotiation"]}],
 "securitySchemes":{"bearer":{"type":"http","scheme":"bearer"}}}
```

## 3.2 הגדרת תרחיש (נטען על ידי המרצה)
ראו `scenarios/market.json`. הזירה מקבלת מהסטודנטית רק שם סוכן, כתובת ו-token. מה הסוכן מוכר נקבע בהצעת המכירה הראשונה שלו, ואין מה לתאם מראש. ההגדרות של הסוכן הן באחריות הסטודנטית (דוגמה: `agent/agent_config.example.json`).

## 3.3 בקשת תור (מתזמר → סוכן)
```json
{"jsonrpc":"2.0","id":"…","method":"message/send","params":{"message":{"role":"user","messageId":"…",
 "parts":[{"kind":"data","data":{"type":"turn","view":{
   "scenario":{…},"you":"a1","round":3,"max_rounds":10,
   "agents":{"a1":{"name":"Dana","status":"online"}},
   "public_messages":[{"from":"a2","text":"…"}],
   "catalog":{"גיטרה":{"seller":"a2","description":"אקוסטית","sold":false}},
   "you_sold":false,"you_bought":false,
   "orders":{"o1":{"by":"a2","side":"sell","item":"גיטרה","price":950,"round":1,"blocked":false}},
   "trades":[{"id":"t1","item":"מנורה","price":80,"seller":"a3","buyer":"a4","round":2}],
   "inbox":[{"from":"a3","text":"(הודעה פרטית)"}]}}}]}}}
```

`orders` כולל את כל ההצעות הפתוחות, של כל הסוכנים, במחיר המעודכן. אפשר לראות את מצב השוק גם בין התורות: `GET /api/rooms/<CODE>`.

**תגובה מחוץ לתור:** `trigger` הוא `null` בתור רגיל. כשמישהו פנה לסוכן הוא מכיל `{from, kind: "bid"|"price_update"|"message", ...}`, והסוכן יכול לענות מיד. `rejected` מכיל את הפעולות הקודמות של הסוכן שנדחו, עם הסיבה.

**אישור אנושי (HITL):** הסוכן חייב לענות בתוך `turn_timeout_sec`. אם האישור עוד לא הגיע הוא מחזיר `pass`, ומפרסם את המחיר המאושר בתור הבא.

## 3.4 תשובת הסוכן
```json
{"jsonrpc":"2.0","id":"…","result":{"kind":"message","role":"agent","messageId":"…",
 "parts":[{"kind":"data","data":{"actions":[
   {"type":"speak","text":"…"},
   {"type":"dm","to":"a3","text":"…"},
   {"type":"post","side":"sell","item":"אופניים","price":800},
   {"type":"speak","to":"a2","text":"…"},
   {"type":"update_price","price":750,"text":"אין קונים, אז אני יורד קצת."},
   {"type":"post","side":"buy","item":"גיטרה","price":700},
   {"type":"accept","oid":"o1"},
   {"type":"pass"}],"tokens":812}}]}}
```
המתזמר דוחה בקוד: פעולה לא מותרת, `to` לא קיים, מוצר שכבר נמכר, קנייה שנייה, `oid` שאינו פתוח. דחייה נרשמת ב-Event Log (`rejected`).

## 3.5 אירועים (Event Log)
`register, start, round, speak, dm(מטא בלבד), post, price_update, trade, rejected, agent_error, finish` + (בהמשך) `coalition, injected_event`.

## 3.6 תוצאה סופית
`reason, trades, scores{agent:{item,first_price,last_price,sold_for,bought,paid,goals_done,tokens}}, rounds`.

## 3.7 כללי המסחר
- הצעת המכירה הראשונה (`post`, `side: "sell"`) קובעת את שם המוצר של הסוכן, ואפשר לצרף `description`. כל הצעת מכירה אחריה מתייחסת לאותו מוצר.
- שני סוכנים יכולים למכור אותו דבר. הזירה מוסיפה את שם המוכר, למשל `מדפסת (ריקי)`.
- `post`: הצעת מכירה למוצר שלך או הצעת קנייה למוצר של אחרת. הצעה חדשה מחליפה את הקודמת שלך על אותו מוצר וצד.
- `update_price`: מחיר חדש למוצר שלך. אפשר בכל תור עד שהמוצר נמכר. נרשם ביומן כ-`price_update` עם המחיר הקודם והחדש.
- `accept`: קבלת הצעה פתוחה של סוכן אחר במחיר שלה.
- מכירה וקנייה שמחיריהן נפגשים נסגרות מיד, במחיר ההצעה שהמתינה.
- כל סוכן מוכר פעם אחת וקונה פעם אחת.
- `blocked: true` בהצעה: העסקה תשאיר סוכן אחר עם המוצר של עצמו בלבד, ולכן היא אפשרית רק בסבב האחרון.
- **מינימום ותקציב לא נבדקים בזירה,** כי היא לא מכירה אותם. ה-Policy Guard של הסוכן אחראי עליהם.
- `text` אפשרי גם ב-`post`, `update_price` ו-`accept`. הוא מוצג יחד עם המהלך, וכך הדיון ברור לצופות.
- `speak` עם `to` הוא פנייה פומבית לסוכן אחד, שיכול לענות מיד.
- כתובת סוכן ושם סוכן מופיעים פעם אחת בלבד בכל זירה.
