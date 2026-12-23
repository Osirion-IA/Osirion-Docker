"use client";

/**
 * Mur de veille — grille d'alertes NON TRAITÉES, quatre par ligne.
 *
 * Écran unique du rôle « poste de veille », et son seul travail : trier. Donc
 * pas de filtres, pas de panneau de détail, pas de pagination — la page est la
 * file d'attente. Une carte qui disparaît est une alerte traitée.
 *
 * Trois partis pris :
 *
 *  • Rafraîchissement SUR ÉVÉNEMENT, pas au chronomètre. La sonde partagée
 *    (lib/alertFeed) interroge le backend ; l'état React n'est remplacé que si
 *    la signature de la file a changé. Une veille de huit heures sur une file
 *    stable ne provoque donc aucun réaffichage — c'est ce qui permet de garder
 *    une image ouverte ou le curseur sur une carte sans se la voir déplacer.
 *
 *  • Les actions sont au SURVOL de la capture : la grille reste des blocs
 *    d'images, lisibles de loin. Corollaire assumé : le clic involontaire
 *    existe, d'où le retour arrière (« Annuler ») après chaque geste.
 *
 *  • « Nouvelle » veut dire ARRIVÉE SOUS LES YEUX de l'opérateur, pas
 *    « statut new » — sur un arriéré, tout serait nouveau et le halo ne
 *    signalerait plus rien. La mise en évidence s'éteint au bout de FRESH_MS.
 */
import { useState, useEffect, useCallback, useRef, useMemo } from "react";
import { Check, X, Eye, Inbox, Undo2, LogOut } from "lucide-react";
import { fetchWithRefresh } from "../../../lib/fetchWithRefresh";
import { logout } from "../../../lib/logout";
import { useAuth } from "../AuthContext";
import { subscribeAlertFeed, refreshAlertFeed, lastAlertFeed } from "../../../lib/alertFeed";
import { relative, timeOnly, parseUtc } from "../../../lib/format";
import { kindLabel, sevColor, snap, placeLabel, VERDICT_LABEL, VERDICT_COLOR } from "./alertMeta";

// Durée pendant laquelle une alerte reste signalée comme « nouvelle ».
const FRESH_MS = 120000;
// Durée du retour arrière proposé après un tri.
const UNDO_MS = 9000;
// Profondeur de l'onglet « Traitées récemment ». Volontairement courte : c'est
// un moyen de revoir ce qu'on vient de faire, pas une console d'historique —
// celle-ci reste le Centre d'alertes, côté administrateur.
const TRAITEES_FENETRE_H = 24;
const TRAITEES_MAX = 60;

export default function WatchWall() {
  const [list, setList] = useState([]);
  const [loading, setLoading] = useState(true);
  const [freshIds, setFreshIds] = useState(() => new Map()); // id → instant d'arrivée
  const [busyId, setBusyId] = useState(null);
  const [zoom, setZoom] = useState(null);      // alerte affichée en grand
  const [undo, setUndo] = useState(null);      // { alert, verbe }
  const [erreur, setErreur] = useState("");
  const [majA, setMajA] = useState(null);
  // "trier" = la file de travail ; "traitees" = ce qui vient d'être tranché.
  const [vue, setVue] = useState("trier");
  const [traitees, setTraitees] = useState([]);
  const [chargeTraitees, setChargeTraitees] = useState(false);
  const sigRef = useRef("");

  // ── Abonnement à la sonde partagée ───────────────────────────────────────
  useEffect(() => {
    const apply = ({ list: recu, fresh, signature }) => {
      if (fresh.length) {
        const now = Date.now();
        setFreshIds((prev) => {
          const m = new Map(prev);
          for (const a of fresh) if (a?.id != null) m.set(a.id, now);
          return m;
        });
      }
      // Le cœur du « ne se rafraîchit qu'en cas de nouveauté » : à signature
      // identique, on ne touche pas à l'état, donc React ne réaffiche rien.
      if (signature !== sigRef.current) {
        sigRef.current = signature;
        setList(recu);
        setMajA(new Date());
      }
      setLoading(false);
    };
    // La sonde tourne peut-être déjà (le son global y est abonné) : on part de
    // son dernier état plutôt que d'attendre le tour suivant.
    const dernier = lastAlertFeed();
    if (!dernier.first) apply({ ...dernier, fresh: [] });
    return subscribeAlertFeed(apply);
  }, []);

  // Extinction des halos « nouvelle » passé FRESH_MS. On ne réaffiche que si
  // quelque chose s'éteint réellement.
  useEffect(() => {
    const t = setInterval(() => {
      setFreshIds((prev) => {
        if (prev.size === 0) return prev;
        const limite = Date.now() - FRESH_MS;
        const m = new Map([...prev].filter(([, instant]) => instant > limite));
        return m.size === prev.size ? prev : m;
      });
    }, 10000);
    return () => clearInterval(t);
  }, []);

  // Fermeture de l'image en grand au clavier (Échap), en plus du clic.
  useEffect(() => {
    if (!zoom) return;
    const onKey = (e) => { if (e.key === "Escape") setZoom(null); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [zoom]);

  // Retrait automatique du bandeau « Annuler ».
  useEffect(() => {
    if (!undo) return;
    const t = setTimeout(() => setUndo(null), UNDO_MS);
    return () => clearTimeout(t);
  }, [undo]);

  // Alertes récemment tranchées. Chargées à la demande, hors de la sonde
  // partagée : celle-ci ne suit que la file à trier, et c'est très bien ainsi
  // — l'historique n'a pas besoin d'être rafraîchi toutes les dix secondes.
  const loadTraitees = useCallback(async () => {
    setChargeTraitees(true);
    try {
      const res = await fetchWithRefresh(`/api/alerts?limit=${TRAITEES_MAX}`);
      const data = res && res.ok ? await res.json() : [];
      const limite = Date.now() - TRAITEES_FENETRE_H * 3600000;
      setTraitees(
        (Array.isArray(data) ? data : []).filter((a) => {
          if (a.status === "new") return false;      // ça, c'est l'autre onglet
          const d = parseUtc(a.created_at);
          return d ? d.getTime() >= limite : false;
        }),
      );
    } finally { setChargeTraitees(false); }
  }, []);

  useEffect(() => { if (vue === "traitees") loadTraitees(); }, [vue, loadTraitees]);

  const post = useCallback(async (id, action, body) => {
    const res = await fetchWithRefresh(`/api/alerts/${id}/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    if (res && res.ok) return null;
    const data = res ? await res.json().catch(() => ({})) : {};
    return data?.message || "Action refusée par le serveur.";
  }, []);

  // Valider = l'alerte est réelle (acquittée). Rejeter = faux positif (résolue
  // avec verdict). Dans les deux cas la carte quitte la file : on l'enlève tout
  // de suite, sans attendre le tour de sonde, pour que le geste ait un effet.
  const trier = useCallback(async (alert, mode) => {
    setBusyId(alert.id);
    setErreur("");
    const [action, body, verbe] = mode === "valider"
      ? ["acknowledge", {}, "validée"]
      : ["resolve", { verdict: "rejected" }, "rejetée"];
    const err = await post(alert.id, action, body);
    setBusyId(null);
    if (err) { setErreur(err); return; }
    if (zoom && zoom.id === alert.id) setZoom(null);
    setList((prev) => prev.filter((a) => a.id !== alert.id));
    setFreshIds((prev) => {
      if (!prev.has(alert.id)) return prev;
      const m = new Map(prev); m.delete(alert.id); return m;
    });
    setUndo({ alert, verbe });
    refreshAlertFeed();
  }, [post, zoom]);

  const annuler = useCallback(async () => {
    if (!undo) return;
    const cible = undo.alert;
    setUndo(null);
    const err = await post(cible.id, "reopen");
    if (err) { setErreur(err); return; }
    sigRef.current = "";          // force la reprise de l'état autoritatif
    refreshAlertFeed();
  }, [undo, post]);

  // Vue d'une alerte = on l'a regardée : son halo n'a plus de raison d'être.
  const voir = useCallback((alert) => {
    setZoom(alert);
    setFreshIds((prev) => {
      if (!prev.has(alert.id)) return prev;
      const m = new Map(prev); m.delete(alert.id); return m;
    });
  }, []);

  // Les nouvelles d'abord — elles sont prioritaires. À l'intérieur de chaque
  // groupe, la file arrive déjà du plus récent au plus ancien.
  const ordonnees = useMemo(() => {
    const neuves = [], reste = [];
    for (const a of list) (freshIds.has(a.id) ? neuves : reste).push(a);
    return [...neuves, ...reste];
  }, [list, freshIds]);

  return (
    <div className="p-5 sm:p-6">
      <div className="flex flex-wrap items-end justify-between gap-3 mb-5">
        <div>
          <h1 className="text-[30px] font-bold text-os-t1 leading-tight">Alertes en direct</h1>
          <p className="text-[13px] text-os-t3 mt-1 inline-flex items-center gap-2">
            <span className="h-2 w-2 rounded-full bg-os-red os-anim-blink" />
            {ordonnees.length === 0 ? "File vide" : `${ordonnees.length} à trier`}
            {majA && (
              <span className="os-num">
                · {majA.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit", second: "2-digit" })}
              </span>
            )}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Deux vues, pas un filtre : « À trier » est le travail, « Traitées »
              sert à revoir ce qu'on vient de faire. Les mélanger reviendrait à
              rallonger la file de travail avec ce qui en est justement sorti. */}
          <div className="inline-flex items-center gap-1 rounded-os border border-os-border bg-os-card p-1">
            {[
              { id: "trier", label: "À trier", n: ordonnees.length },
              { id: "traitees", label: "Traitées", n: vue === "traitees" ? traitees.length : null },
            ].map((v) => (
              <button key={v.id} onClick={() => setVue(v.id)}
                className={`rounded-os px-3.5 py-2 text-[13px] font-semibold inline-flex items-center gap-1.5 ${
                  vue === v.id ? "bg-os-primary text-os-on-primary" : "text-os-t3 hover:text-os-t1"}`}>
                {v.label}
                {v.n !== null && <span className="os-num text-[11px] opacity-70">{v.n}</span>}
              </button>
            ))}
          </div>
          <Deconnexion />
        </div>
      </div>

      {erreur && (
        <div role="status" aria-live="polite"
          className="mb-4 rounded-os border border-os-red/50 bg-os-card px-4 py-2.5 text-[13px] text-os-t1">
          {erreur}
        </div>
      )}

      {vue === "traitees" ? (
        chargeTraitees ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
            {[0, 1, 2, 3].map((i) => <SkeletonCarte key={i} />)}
          </div>
        ) : traitees.length === 0 ? (
          <div className="rounded-os-lg border border-os-border bg-os-card py-20 text-center">
            <Inbox className="h-10 w-10 mx-auto mb-3 text-os-t4" strokeWidth={1.6} />
            <p className="text-[14px] text-os-t2 font-semibold">
              Rien de traité ces dernières {TRAITEES_FENETRE_H} heures
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
            {traitees.map((a) => (
              <Carte key={a.id} alert={a} lecture onVoir={() => setZoom(a)} />
            ))}
          </div>
        )
      ) : loading ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
          {[0, 1, 2, 3, 4, 5, 6, 7].map((i) => <SkeletonCarte key={i} />)}
        </div>
      ) : ordonnees.length === 0 ? (
        <div className="rounded-os-lg border border-os-border bg-os-card py-20 text-center">
          <Inbox className="h-10 w-10 mx-auto mb-3 text-os-t4" strokeWidth={1.6} />
          <p className="text-[14px] text-os-t2 font-semibold">Aucune alerte à traiter</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
          {ordonnees.map((a) => (
            <Carte key={a.id} alert={a} neuve={freshIds.has(a.id)} busy={busyId === a.id}
              onValider={() => trier(a, "valider")} onRejeter={() => trier(a, "rejeter")}
              onVoir={() => voir(a)} />
          ))}
        </div>
      )}

      {zoom && <Loupe alert={zoom} onClose={() => setZoom(null)}
        lecture={vue === "traitees"}
        onValider={() => trier(zoom, "valider")} onRejeter={() => trier(zoom, "rejeter")}
        busy={busyId === zoom.id} />}

      {undo && (
        <div role="status" aria-live="polite"
          className="fixed bottom-5 left-1/2 -translate-x-1/2 z-[70] os-anim-toastin
                     rounded-os-lg border border-os-border-2 bg-os-card shadow-2xl
                     px-4 py-3 flex items-center gap-3 max-w-[calc(100vw-2rem)]">
          <span className="text-[13px] text-os-t2 truncate">
            Alerte <span className="os-num">#{undo.alert.id}</span> {undo.verbe}
          </span>
          <button onClick={annuler}
            className="shrink-0 inline-flex items-center gap-1.5 rounded-os border border-os-border-2
                       px-2.5 py-1.5 text-[12px] font-semibold text-os-t1 hover:border-os-primary">
            <Undo2 className="h-3.5 w-3.5" /> Annuler
          </button>
        </div>
      )}
    </div>
  );
}

// Squelette calqué sur la carte réelle : même image 16/9, mêmes trois lignes.
// Un squelette de forme différente ferait sauter la grille au chargement, ce
// qui est précisément ce qu'un squelette est censé éviter.
function SkeletonCarte() {
  return (
    <div className="rounded-os-lg border border-os-border bg-os-card overflow-hidden">
      <div className="aspect-[16/9] os-skeleton rounded-none" />
      <div className="p-3 space-y-2">
        <div className="os-skeleton h-[13px] w-1/2" />
        <div className="os-skeleton h-[11px] w-2/3" />
        <div className="os-skeleton h-[11px] w-1/3" />
      </div>
    </div>
  );
}

// ── Carte ───────────────────────────────────────────────────────────────────
function Carte({ alert, neuve, busy, lecture, onValider, onRejeter, onVoir }) {
  const image = snap(alert.snapshot_url);
  const lieu = placeLabel(alert);
  return (
    <article
      className={`group relative rounded-os-lg bg-os-card overflow-hidden border transition-colors
                  ${neuve ? "border-os-amber os-anim-fresh" : "border-os-border hover:border-os-border-2"}`}
    >
      <div className="relative aspect-[16/9] bg-os-card-2 overflow-hidden">
        {image ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={image} alt="" className="h-full w-full object-cover" />
        ) : (
          <span className="absolute inset-0 grid place-items-center os-num text-[11px] text-os-t4">
            SANS CAPTURE
          </span>
        )}

        {neuve && (
          <span className="absolute top-2 left-2 rounded-os bg-os-amber px-1.5 py-0.5
                           text-[10px] font-bold uppercase tracking-wide text-[#2e3b3c]">
            Nouvelle
          </span>
        )}

        {/* Actions au survol. Toujours visibles sous `sm` : un écran tactile n'a
            pas de survol, et les boutons y seraient inatteignables.
            `group-focus-within` les fait apparaître à la navigation clavier. */}
        <div
          className="absolute inset-0 flex items-center justify-center gap-2 bg-black/60
                     opacity-100 transition-opacity
                     sm:opacity-0 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100"
        >
          {/* Une alerte déjà tranchée ne se re-trie pas depuis cet écran : on
              n'y propose que de revoir l'image. */}
          {!lecture && (
            <>
              <ActionBtn label="Valider" tone="green" busy={busy} onClick={onValider} icon={Check} />
              <ActionBtn label="Rejeter" tone="red" busy={busy} onClick={onRejeter} icon={X} />
            </>
          )}
          <ActionBtn label="Voir" tone="neutre" onClick={onVoir} icon={Eye} />
        </div>
      </div>

      {/* Libellé sous l'image : type d'alerte, puis où et quand. */}
      <div className="p-3">
        <p className="text-[13px] font-bold truncate" style={{ color: sevColor(alert.severity) }}>
          {kindLabel(alert.kind)}
        </p>
        {lieu && <p className="text-[12px] text-os-t2 truncate mt-0.5">{lieu}</p>}
        <p className="text-[11px] text-os-t3 truncate mt-0.5">
          {alert.camera_name || `Caméra ${alert.camera_id ?? "?"}`}
        </p>
        <p className="os-num text-[11px] text-os-t4 mt-1">
          {timeOnly(alert.created_at, { seconds: false })} · {relative(alert.created_at)}
        </p>
        {/* Le verdict, pas le statut : il dit ce que l'opérateur a jugé, et
            distingue une alerte réellement tranchée d'une alerte périmée faute
            d'avoir été regardée. */}
        {lecture && alert.verdict && (
          <p className="text-[11px] font-bold mt-1.5" style={{ color: VERDICT_COLOR[alert.verdict] || "var(--os-t4)" }}>
            {VERDICT_LABEL[alert.verdict] || alert.verdict}
          </p>
        )}
      </div>
    </article>
  );
}

const TONES = {
  green: "bg-os-green text-white hover:brightness-110",
  red: "bg-os-red text-white hover:brightness-110",
  neutre: "bg-white/95 text-[#2e3b3c] hover:bg-white",
};

function ActionBtn({ label, tone, icon: Icon, busy, onClick }) {
  return (
    <button onClick={onClick} disabled={busy} title={label} aria-label={label}
      className={`inline-flex flex-col items-center gap-1 rounded-os px-3 py-2 text-[11px] font-bold
                  disabled:opacity-40 disabled:cursor-not-allowed ${TONES[tone]}`}>
      <Icon className="h-4 w-4" strokeWidth={2.4} />
      {label}
    </button>
  );
}

// ── Image en grand ──────────────────────────────────────────────────────────
function Loupe({ alert, onClose, lecture, onValider, onRejeter, busy }) {
  const image = snap(alert.snapshot_url);
  const lieu = placeLabel(alert);
  return (
    // Le clic sur le FOND ferme ; `stopPropagation` sur le contenu évite qu'un
    // clic sur l'image compte comme un clic à côté.
    <div onClick={onClose} role="dialog" aria-modal="true" aria-label={kindLabel(alert.kind)}
      className="fixed inset-0 z-[80] bg-black/80 backdrop-blur-sm p-4 sm:p-8 flex flex-col items-center justify-center gap-3">
      <button onClick={onClose} aria-label="Fermer"
        className="absolute top-4 right-4 h-10 w-10 grid place-items-center rounded-os
                   bg-white/10 text-white hover:bg-white/20">
        <X className="h-5 w-5" />
      </button>

      <div onClick={(e) => e.stopPropagation()} className="max-w-full max-h-[75vh] flex flex-col items-center gap-3">
        {image ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={image} alt="" className="max-h-[70vh] max-w-full object-contain rounded-os-lg" />
        ) : (
          <p className="text-white/70 text-[13px]">Aucune capture pour cette alerte.</p>
        )}
        <div className="text-center">
          <p className="text-[15px] font-bold text-white">{kindLabel(alert.kind)}</p>
          <p className="text-[13px] text-white/70">
            {[lieu, alert.camera_name || (alert.camera_id ? `Caméra ${alert.camera_id}` : "")]
              .filter(Boolean).join(" · ")}
          </p>
          <p className="os-num text-[12px] text-white/50 mt-0.5">
            {timeOnly(alert.created_at, { seconds: false })} · {relative(alert.created_at)}
          </p>
        </div>
        {lecture ? (
          alert.verdict && (
            <p className="text-[13px] font-bold" style={{ color: VERDICT_COLOR[alert.verdict] || "#fff" }}>
              {VERDICT_LABEL[alert.verdict] || alert.verdict}
            </p>
          )
        ) : (
          <div className="flex items-center gap-2">
            <ActionBtn label="Valider" tone="green" busy={busy} onClick={onValider} icon={Check} />
            <ActionBtn label="Rejeter" tone="red" busy={busy} onClick={onRejeter} icon={X} />
          </div>
        )}
      </div>
    </div>
  );
}

// Délai pendant lequel une demande de déconnexion attend d'être confirmée.
const CONFIRM_LOGOUT_MS = 6000;

/**
 * Déconnexion du poste de veille — en DEUX TEMPS. Un écran mural déconnecté par
 * un clic involontaire resterait sur l'écran de connexion, et la veille
 * s'arrêterait sans que personne ne le remarque. Le premier clic ne fait que
 * demander confirmation ; sans réponse, la demande retombe d'elle-même.
 */
function Deconnexion() {
  const user = useAuth();
  const [confirmer, setConfirmer] = useState(false);
  const [enCours, setEnCours] = useState(false);

  useEffect(() => {
    if (!confirmer || enCours) return;
    const t = setTimeout(() => setConfirmer(false), CONFIRM_LOGOUT_MS);
    return () => clearTimeout(t);
  }, [confirmer, enCours]);

  const compte = user?.fullName || user?.email || "ce poste";

  if (!confirmer) {
    return (
      <button onClick={() => setConfirmer(true)} title={`Connecté : ${compte}`}
        className="rounded-os border border-os-border bg-os-card px-3.5 py-3 text-[13px] font-semibold text-os-t3 hover:text-os-t1 inline-flex items-center gap-2">
        <LogOut className="h-4 w-4" strokeWidth={1.9} />
        Se déconnecter
      </button>
    );
  }

  return (
    <div role="group" aria-label="Confirmer la déconnexion"
      className="inline-flex items-center gap-1 rounded-os border border-os-red/50 bg-os-card p-1">
      <button
        onClick={async () => { setEnCours(true); await logout(); }}
        disabled={enCours}
        className="rounded-os bg-os-red px-3.5 py-2 text-[13px] font-semibold text-white inline-flex items-center gap-2 disabled:opacity-60">
        <LogOut className="h-4 w-4" strokeWidth={1.9} />
        {enCours ? "Déconnexion…" : "Confirmer la déconnexion"}
      </button>
      <button onClick={() => setConfirmer(false)} disabled={enCours}
        className="rounded-os px-3 py-2 text-[13px] font-semibold text-os-t3 hover:text-os-t1">
        Annuler
      </button>
    </div>
  );
}
