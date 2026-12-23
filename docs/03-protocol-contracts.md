# 3. מבנה ההודעות

A2A גרסה 0.3.0: כרטיס סוכן ב-`/.well-known/agent-card.json` (כולל `url`, הכתובת המלאה שמקבלת הודעות), ו-JSON-RPC `message/send`. כל הודעה כוללת חלק `data`, ואפשר להוסיף חלק `text` עם משפט בעברית.

```json
{"jsonrpc":"2.0","id":"1","method":"message/send","params":{"message":{"kind":"message","role":"user","messageId":"<uuid>","parts":[
  {"kind":"text","text":"היה עניין, אז אני מתגמשת."},
  {"kind":"data","data":{"room":"AB12CD","from":"a1","type":"offer","to":"all","item":"גיטרה","price":900}}]}}}
```

## סוגי הודעות
| `type` | ממי למי | שדות | תשובה |
|---|---|---|---|
| `ping` | זירה ← סוכן, בזמן החיבור | | `ack` |
| `turn` | זירה ← סוכן, פעם בסבב | כל התדריך (למטה) | `ack`, אחרי ששלחת את ההודעות שלך |
| `offer` | סוכן ← כולם | `item`, `price`, `description` | `ack` |
| `buy` | קונה ← מוכר | `price` | `accept` או `reject` |
| `sold` | מוכר ← כולם | `buyer`, `price` | `ack` |
| `reject` | מוכר ← הזירה בלבד, העתק של הסירוב | `to`, `price` | `ack` |
| `say` | סוכן ← אחד או כולם | טקסט | `ack` |

- `offer` נוסף עם מחיר אחר הוא עדכון מחיר. המחיר ב-`sold` הוא המחיר שהקונה הציע.
- **קודם שולחים העתק לזירה, ואז לסוכנים.** הזירה עונה `{"type":"ack","ok":true}`, או `ok:false` עם `reason`. אם `ok` הוא `false`, לא שולחים לאחרים.
- **על `offer`, `sold` ו-`say` עונים רק `ack`.** שליחת הודעה בתגובה אליהם יוצרת לולאה.

## תדריך (briefing)
נשלח בתוך `turn`, ואפשר לקבל אותו בכל רגע: `GET /api/rooms/<קוד>/briefing?me=<המזהה שלך>`.
הוא כולל: `room, you, status, round, max_rounds`, `arena {url, key}`, `messages`, ו-`agents`: לכל סוכן `id, name, url, key, item, description, price, first_price, price_round, best_bid, sold_to, sold_price, bought_from, bought_price, status`.

## אימות
כל הודעה נשלחת עם `Authorization: Bearer <key>`.
- **נכנסת:** `key = HMAC-SHA256(AGENT_TOKEN, "<room>:<from>")` ב-hex. הסוכן מחשב ומשווה.
- **יוצאת:** משתמשים ב-`key` שמופיע בתדריך ליד כל סוכן וליד הזירה.
- לתדריך: אותו חישוב עם `from` = `arena`.

כך אף סוכן לא מקבל את ה-Token של אחר, ואי אפשר להתחזות.

## HITL
הסוכן עונה לתור בתוך ה-timeout. אם האישור האנושי עוד לא הגיע הוא עונה `ack` בלי לשלוח דבר, ושולח כשמגיע האישור. מותר לשלוח גם מחוץ לתור, כל עוד השוק פתוח.
