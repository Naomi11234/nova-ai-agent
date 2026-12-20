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
ראו `scenarios/budget.json`. שדות: `title, description, goal, allowed_actions, forbidden, limits{max_rounds,max_messages_per_turn,turn_timeout_sec,max_failures}, end_conditions, tie_break, agent_config_schema[]`.
`agent_config_schema` מגדיר **דינמית** את טופס ההגדרה לסטודנטית. סוגי שדה: `weights | amounts | number | text | list | bool`, עם `private:true` למידע שאסור לצאת מהסוכן.

## 3.3 בקשת תור (מתזמר → סוכן)
```json
{"jsonrpc":"2.0","id":"…","method":"message/send","params":{"message":{"role":"user","messageId":"…",
 "parts":[{"kind":"data","data":{"type":"turn","view":{
   "scenario":{…},"you":"a1","round":3,"max_rounds":8,
   "agents":{"a1":{"name":"Dana","status":"online"}},
   "public_messages":[{"from":"a2","text":"…"}],
   "proposals":{"p1":{"by":"a2","allocation":{…},"votes":{"a2":true}}},
   "inbox":[{"from":"a3","text":"(הודעה פרטית)"}]}}}]}}}
```

## 3.4 תשובת הסוכן
```json
{"jsonrpc":"2.0","id":"…","result":{"kind":"message","role":"agent","messageId":"…",
 "parts":[{"kind":"data","data":{"actions":[
   {"type":"speak","text":"…"},
   {"type":"dm","to":"a3","text":"…"},
   {"type":"propose","allocation":{"labs":300000,"…":0}},
   {"type":"vote","pid":"p1","approve":true},
   {"type":"pass"}],"tokens":812}}]}}
```
המתזמר דוחה בקוד: פעולה לא מותרת, `to` לא קיים, הצעה שסכומה שונה מהתקציב, `pid` לא קיים. דחייה נרשמת ב-Event Log (`rejected`).

## 3.5 אירועים (Event Log)
`register, start, round, speak, dm(מטא בלבד), propose, vote, rejected, agent_error, finish` + (בהמשך) `coalition, deal, injected_event, budget_change`.

## 3.6 תוצאה סופית
`winner_proposal, reason, allocation, votes, scores{agent:{utility,red_lines_respected,tokens}}, rounds`.

## 3.7 סוגי תרחיש (`kind`)
- `allocation`: `propose {allocation}`, `vote`.
- `choice`: `propose {option}`, `vote`; `goals.blocked` נאכף גם בצד המתזמר.
- `market`: `post {side: sell|buy, item, price}` ו-`accept {oid}`. הצעה חדשה מחליפה את הקודמת של אותו סוכן על אותו מוצר וצד; הצעות שנחתכות נסגרות מיד במחיר ההצעה שהמתינה. ה-view כולל `orders` (פתוחות) ו-`trades`. המתזמר אוכף את מחירי המינימום/מקסימום שהוצהרו ב-`goals` (`sell`/`buy`). השוק נסגר כשכל היעדים הושגו, אחרי `idle_rounds` סבבים בלי פעילות, או בסוף הסבבים.
