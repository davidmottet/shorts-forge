#!/usr/bin/env python3
"""Envoi YouTube (22 oct. 2026) : workflows ShortsPublierEn (chaîne anglaise) et ShortsPublierFr (chaîne française, 23 oct.). Lit tout Grist, prend les Shorts qui ont
une vidéo de la langue, un titre YouTube de la langue et pas la langue dans Publié ; envoie vidéo + .srt, ajoute la langue à Publié, bilan ntfy.
23 oct. 2026 : plus de plafond par passage (MAX = 0, à la demande de David) ; chaque appel à l'API (videos.insert,
captions.insert) est écrit dans la table Grist JournalYouTube (preuves pour l'audit de quota) ; un envoi de vidéo en échec
arrête le lot et envoie une alerte ntfy prioritaire avec la raison donnée par Google.
Usage : n8n_youtube.py <id credential> [plafond, 0 = aucun] [en|fr]"""
import json, sys

N8N = "/srv/stack/shorts/n8n/"
DOC = "https://grist.lan.example.com/api/docs/GRIST_DOC_ID/tables/Shorts/"
JOURNAL = "https://grist.lan.example.com/api/docs/GRIST_DOC_ID/tables/JournalYouTube/records"
RUNNER = "http://shorts-runner:8000/file"
NTFY = {"httpHeaderAuth": {"id": "CRED_NTFY", "name": "Header Auth account"}}
GRIST = {"httpHeaderAuth": {"id": "CRED_GRIST", "name": "Grist"}}
YT_ID = sys.argv[1] if len(sys.argv) > 1 else ""
MAX = sys.argv[2] if len(sys.argv) > 2 else "0"     # 0 = pas de plafond ; 1 pour un essai
LANG = sys.argv[3] if len(sys.argv) > 3 else "en"
L = {"en": {"id": "ShortsPublierEn", "nom": "anglais", "sfx": "_en", "cred": "YouTube", "langue": "English", "minute": 0},
     "fr": {"id": "ShortsPublierFr", "nom": "français", "sfx": "", "cred": "YouTube FR", "langue": "Français", "minute": 30}}[LANG]
YT = {"youTubeOAuth2Api": {"id": YT_ID, "name": L["cred"]}} if YT_ID else None

def node(name, typ, ver, pos, params, cred=None, **kw):
    n = {"name": name, "type": typ, "typeVersion": ver, "position": pos, "parameters": params}
    if cred: n["credentials"] = cred
    n.update(kw)
    return n

def code(name, pos, js, each=False):
    p = {"jsCode": js}
    if each: p["mode"] = "runOnceForEachItem"
    return node(name, "n8n-nodes-base.code", 2, pos, p)

def grist_post(name, pos, url, body):
    return node(name, "n8n-nodes-base.httpRequest", 4.2, pos, {"url": url, "method": "POST",
                "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth", "sendBody": True,
                "specifyBody": "json", "jsonBody": body, "options": {}}, GRIST, onError="continueRegularOutput")

CHOIX = """// Shorts à publier en %NOM% : vidéo .%LANG%.mp4 dans Fichier, titre YouTube en %NOM%, « %LANG% » absent de Publié
const MAX = %MAX%;            // 0 = pas de plafond (depuis le 23 oct. 2026) ; le quota se lit dans JournalYouTube
const recs = ($input.first().json.records || []).slice().sort((a, b) => (a.fields.manualSort || 0) - (b.fields.manualSort || 0));
const out = [];
let reste = 0;
for (const r of recs) {
  const f = r.fields || {};
  const pub = Array.isArray(f.Publie) ? f.Publie.slice(1) : [];
  const video = String(f.Fichier || '').split('\\n').map(s => s.trim()).find(s => s.endsWith('.%LANG%.mp4'));
  if (!video || !f.YT_Titre%SFX% || pub.includes('%LANG%')) continue;
  if (MAX && out.length >= MAX) { reste++; continue; }
  let publishAt = '';
  if (f.Publier_le%SFX% && f.Publier_le%SFX% * 1000 > Date.now()) publishAt = new Date(f.Publier_le%SFX% * 1000).toISOString().slice(0, 10) + 'T16:00:00Z';
  // Date de publication effective, écrite dans Publier_le%SFX% (date Grist = minuit UTC en secondes) : le jour programmé, sinon aujourd'hui (24 oct. 2026)
  const jour = publishAt ? publishAt.slice(0, 10) : new Date().toLocaleDateString('en-CA', { timeZone: 'Europe/Paris' });
  const date_pub = Math.floor(Date.parse(jour + 'T00:00:00Z') / 1000);
  out.push({ json: {
    id: r.id, titre: f.Titre, video, srt: video.replace(/\\.mp4$/, '.srt'),
    title: f.YT_Titre%SFX%.slice(0, 100), description: f.YT_Description%SFX% || '',
    tags: String(f.YT_Tags%SFX% || '').split(',').map(t => t.trim()).filter(Boolean).join(','),
    privacy: publishAt ? 'private' : 'public', publishAt, date_pub,
    publie: ['L', ...pub, '%LANG%'], reste, rang: out.length + 1,
  } });
}
for (const o of out) { o.json.reste = reste; o.json.total = out.length; }
return out;"""

# Une ligne du journal : heure UTC, jour de quota (minuit heure du Pacifique), appel, résultat, raison Google, exécution n8n
LIGNE = """function ligne(appel, short, ok, err, video) {
  const now = new Date();
  let jour = '';
  try { jour = now.toLocaleDateString('en-CA', { timeZone: 'America/Los_Angeles' }); } catch (e) {}
  const brut = err ? (typeof err === 'string' ? err : JSON.stringify(err)) : '';
  const raison = (brut.match(/quotaExceeded|uploadLimitExceeded|dailyLimitExceeded|rateLimitExceeded|userRateLimitExceeded|forbidden|invalid_grant|unauthorized/i) || [''])[0];
  const code = String((err && (err.httpCode || err.status)) || (brut.match(/\\b(4\\d\\d|5\\d\\d)\\b/) || [''])[0]);
  const message = err ? [err.message, err.description].filter(Boolean).join(' | ') || brut : '';
  return { Quand: now.toISOString(), Jour_Pacifique: jour, Chaine: '%LANG%', Appel: appel, Short: short, Resultat: ok ? 'ok' : 'échec',
           Code: code, Raison: raison, Message: message.slice(0, 1000), Brut: brut.slice(0, 4000), Video: video || '',
           Execution: String($execution.id) };
}
"""

ENVOI_OK = LIGNE + """const s = $('Boucle').item.json;
return { json: { records: [{ fields: ligne('videos.insert', s.titre, true, null, $json.uploadId) }] } };"""

ENVOI_ECHEC = LIGNE + """// L'envoi de la vidéo a échoué : on journalise, on arrête le lot (pas de retour vers Boucle) et on prévient
const s = $('Boucle').item.json;
const err = $json.error || $json;
const l = ligne('videos.insert', s.titre, false, err, '');
const quota = /quota|limit/i.test(l.Raison + ' ' + l.Message);
const msg = (quota ? 'Quota YouTube atteint' : 'Envoi YouTube en échec') + ' au Short ' + s.rang + '/' + s.total + ' : ' + s.titre + '\\n' +
  (s.rang - 1) + ' Short(s) envoyé(s) avant dans ce passage, ' + (s.total - s.rang + 1 + (s.reste || 0)) + ' non envoyé(s) (repris au prochain passage).\\n' +
  'Raison : ' + (l.Raison || '?') + (l.Code ? ' (HTTP ' + l.Code + ')' : '') + '\\n' +
  'Message : ' + (l.Message || '?').slice(0, 400) + '\\n' +
  'Heure : ' + l.Quand + ' (jour de quota ' + l.Jour_Pacifique + ', heure du Pacifique)\\n' +
  'Exécution n8n ' + l.Execution + ' ; détail dans Grist, table JournalYouTube.';
return { json: { records: [{ fields: l }], msg, titre: quota ? 'YouTube %LANG% : quota atteint' : 'YouTube %LANG% : envoi en échec' } };"""

SOUS_TITRES = """// captions.insert en multipart/related : métadonnées JSON puis le .srt de la langue
const b = 'forgesrt';
const meta = { snippet: { videoId: $('Envoyer sur YouTube').item.json.uploadId, language: '%LANG%', name: '%LANGUE%' } };
const body = `--${b}\\r\\nContent-Type: application/json; charset=UTF-8\\r\\n\\r\\n${JSON.stringify(meta)}\\r\\n` +
  `--${b}\\r\\nContent-Type: application/x-subrip; charset=UTF-8\\r\\n\\r\\n${$json.srt}\\r\\n--${b}--\\r\\n`;
return { json: { body } };"""

RESULTAT = LIGNE + """const s = $('Boucle').item.json;
const vid = $('Envoyer sur YouTube').item.json.uploadId;
const l = ligne('captions.insert', s.titre, !$json.error, $json.error, vid);
return { json: { titre: s.titre, url: 'https://youtube.com/shorts/' + vid, programme: s.publishAt, sous_titres: !$json.error,
                 raison_st: l.Raison, records: [{ fields: l }] } };"""

RETOUR = """const r = $('Résultat').item.json;
return { json: { titre: r.titre, url: r.url, programme: r.programme, sous_titres: r.sous_titres, raison_st: r.raison_st } };"""

BILAN = """const r = $input.all().map(i => i.json).filter(j => j.url);
if (!r.length) return [];
const reste = $('À publier').first().json.reste;
const lignes = r.map(j => '• ' + j.titre + (j.programme ? ' (le ' + j.programme.slice(0, 10) + ')' : '') + (j.sous_titres ? '' : ' — sous-titres en échec' + (j.raison_st ? ' (' + j.raison_st + ')' : '')) + '\\n  ' + j.url);
return [{ json: { msg: r.length + ' Short(s) envoyé(s) en %NOM%' + (reste ? ', ' + reste + ' restant(s) pour les prochains jours' : ', plus rien en attente') + '\\n' + lignes.join('\\n') } }];"""

def ntfy(name, pos, title, tags, prio):
    return node(name, "n8n-nodes-base.httpRequest", 4.2, pos, {"method": "POST", "url": "http://ntfy:80/journal",
                "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth",
                "sendHeaders": True, "headerParameters": {"parameters": [{"name": "Title", "value": title},
                                                                            {"name": "Tags", "value": tags},
                                                                            {"name": "Priority", "value": prio}]},
                "sendBody": True, "contentType": "raw", "rawContentType": "text/plain", "body": "={{ $json.msg }}", "options": {}}, NTFY)

yt_opts = {"description": "={{ $('Boucle').item.json.description }}", "tags": "={{ $('Boucle').item.json.tags }}",
           "defaultLanguage": LANG, "privacyStatus": "={{ $('Boucle').item.json.privacy }}",
           "selfDeclaredMadeForKids": True, "notifySubscribers": True}
def loc(js): return js.replace("%LANG%", LANG).replace("%SFX%", L["sfx"]).replace("%LANGUE%", L["langue"]).replace("%NOM%", L["nom"])
CHOIX = loc(CHOIX.replace("%MAX%", MAX)); LIGNE = loc(LIGNE); SOUS_TITRES = loc(SOUS_TITRES); BILAN = loc(BILAN)
ENVOI_OK, ENVOI_ECHEC, RESULTAT = loc(ENVOI_OK), loc(ENVOI_ECHEC), loc(RESULTAT)
RECORDS = "={{ JSON.stringify({ records: $json.records }) }}"
nodes = [
    node("Lancer à la main", "n8n-nodes-base.manualTrigger", 1, [0, 0], {}),
    node("Chaque jour à 10 h", "n8n-nodes-base.scheduleTrigger", 1.2, [0, 200], {"rule": {"interval": [{"triggerAtHour": 10, "triggerAtMinute": L["minute"]}]}}),
    node("Lire Grist", "n8n-nodes-base.httpRequest", 4.2, [220, 100], {"url": DOC + "records", "authentication": "genericCredentialType",
         "genericAuthType": "httpHeaderAuth", "options": {}}, GRIST),
    code("À publier", [440, 100], CHOIX),
    node("Boucle", "n8n-nodes-base.splitInBatches", 3, [660, 100], {"batchSize": 1, "options": {}}),
    node("Télécharger la vidéo", "n8n-nodes-base.httpRequest", 4.2, [880, 200], {"url": RUNNER, "sendQuery": True,
         "queryParameters": {"parameters": [{"name": "path", "value": "={{ $json.video }}"}]},
         "options": {"response": {"response": {"responseFormat": "file", "outputPropertyName": "data"}}}}),
    node("Envoyer sur YouTube", "n8n-nodes-base.youTube", 1, [1100, 200], {"resource": "video", "operation": "upload",
         "title": "={{ $('Boucle').item.json.title }}", "regionCode": "FR", "categoryId": "1", "binaryProperty": "data",
         "options": yt_opts}, YT, onError="continueErrorOutput"),
    code("Ligne envoi", [1320, 200], ENVOI_OK, each=True),
    grist_post("Journal envoi", [1540, 200], JOURNAL, RECORDS),
    node("Ajouter en à Publié", "n8n-nodes-base.httpRequest", 4.2, [1760, 200], {"url": DOC + "records", "method": "PATCH",
         "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth", "sendBody": True, "specifyBody": "json",
         "jsonBody": "={{ JSON.stringify({ records: [{ id: $('Boucle').item.json.id, fields: { Publie: $('Boucle').item.json.publie, Publier_le" + L["sfx"] + ": $('Boucle').item.json.date_pub } }] }) }}",
         "options": {}}, GRIST),
    node("Télécharger le srt", "n8n-nodes-base.httpRequest", 4.2, [1980, 200], {"url": RUNNER, "sendQuery": True,
         "queryParameters": {"parameters": [{"name": "path", "value": "={{ $('Boucle').item.json.srt }}"}]},
         "options": {"response": {"response": {"responseFormat": "text", "outputPropertyName": "srt"}}}}, onError="continueRegularOutput"),
    code("Préparer les sous-titres", [2200, 200], SOUS_TITRES, each=True),
    node("Envoyer les sous-titres", "n8n-nodes-base.httpRequest", 4.2, [2420, 200], {"method": "POST",
         "url": "https://www.googleapis.com/upload/youtube/v3/captions?part=snippet&uploadType=multipart",
         "authentication": "predefinedCredentialType", "nodeCredentialType": "youTubeOAuth2Api", "sendBody": True,
         "contentType": "raw", "rawContentType": "multipart/related; boundary=forgesrt", "body": "={{ $json.body }}", "options": {}},
         YT, onError="continueRegularOutput"),
    code("Résultat", [2640, 200], RESULTAT, each=True),
    grist_post("Journal sous-titres", [2860, 200], JOURNAL, RECORDS),
    code("Retour", [3080, 200], RETOUR, each=True),
    code("Ligne échec", [1320, 420], ENVOI_ECHEC, each=True),
    grist_post("Journal échec", [1540, 420], JOURNAL, RECORDS),
    node("Message d'alerte", "n8n-nodes-base.code", 2, [1760, 420], {"mode": "runOnceForEachItem",
         "jsCode": "return { json: $('Ligne échec').item.json };"}),
    ntfy("Alerte ntfy", [1980, 420], "={{ $json.titre }}", "warning", "high"),
    code("Bilan", [880, -50], BILAN),
    ntfy("ntfy", [1100, -50], "Shorts : YouTube " + L["nom"], "arrow_up", "default"),
]
def to(n): return [[{"node": n, "type": "main", "index": 0}]]
conn = {"Lancer à la main": {"main": to("Lire Grist")}, "Chaque jour à 10 h": {"main": to("Lire Grist")},
        "Lire Grist": {"main": to("À publier")}, "À publier": {"main": to("Boucle")},
        "Boucle": {"main": [[{"node": "Bilan", "type": "main", "index": 0}], [{"node": "Télécharger la vidéo", "type": "main", "index": 0}]]},
        "Télécharger la vidéo": {"main": to("Envoyer sur YouTube")},
        "Envoyer sur YouTube": {"main": [[{"node": "Ligne envoi", "type": "main", "index": 0}], [{"node": "Ligne échec", "type": "main", "index": 0}]]},
        "Ligne envoi": {"main": to("Journal envoi")}, "Journal envoi": {"main": to("Ajouter en à Publié")},
        "Ajouter en à Publié": {"main": to("Télécharger le srt")}, "Télécharger le srt": {"main": to("Préparer les sous-titres")},
        "Préparer les sous-titres": {"main": to("Envoyer les sous-titres")}, "Envoyer les sous-titres": {"main": to("Résultat")},
        "Résultat": {"main": to("Journal sous-titres")}, "Journal sous-titres": {"main": to("Retour")}, "Retour": {"main": to("Boucle")},
        "Ligne échec": {"main": to("Journal échec")}, "Journal échec": {"main": to("Message d'alerte")},
        "Message d'alerte": {"main": to("Alerte ntfy")},
        "Bilan": {"main": to("ntfy")}}
w = {"id": L["id"], "name": "Shorts : publier en " + L["nom"] + " sur YouTube", "active": False,
     "settings": {"executionOrder": "v1", "errorWorkflow": "ErreurN8nNtfy"}, "nodes": nodes, "connections": conn}
open(N8N + "shorts-publier-" + LANG + ".json", "w").write(json.dumps(w, ensure_ascii=False, indent=2) + "\n")

# Installeur ponctuel : table JournalYouTube (une ligne par appel à l'API YouTube)
cols = ["Quand", "Jour_Pacifique", "Chaine", "Appel", "Short", "Resultat", "Code", "Raison", "Message", "Brut", "Video", "Execution"]
inst = {"id": "ShortsInstallerJournalYT", "name": "Shorts : table JournalYouTube dans Grist", "active": False,
        "settings": {"executionOrder": "v1"}, "connections": {"Lancer à la main": {"main": to("Créer la table")}},
        "nodes": [node("Lancer à la main", "n8n-nodes-base.manualTrigger", 1, [0, 0], {}),
                  node("Créer la table", "n8n-nodes-base.httpRequest", 4.2, [220, 0], {"url": DOC.replace("Shorts/", ""), "method": "POST",
                       "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth", "sendBody": True, "specifyBody": "json",
                       "jsonBody": json.dumps({"tables": [{"id": "JournalYouTube", "columns": [{"id": c, "fields": {"label": c, "type": "Text"}} for c in cols]}]}),
                       "options": {}}, GRIST)]}
open(N8N + "shorts-installer-journal-yt.json", "w").write(json.dumps(inst, ensure_ascii=False, indent=2) + "\n")
print("ok", L["id"], "avec credential " + L["cred"] if YT else "sans credential", "MAX =", MAX)
