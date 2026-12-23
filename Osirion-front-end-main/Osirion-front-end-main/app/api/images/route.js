import { NextResponse } from "next/server";

const BACKEND = process.env.NEXT_PUBLIC_BASE_BACKEND_URL;

// Seules les captures d'événements passent : snapshots/<uuid hex>.<ext>, le nom
// que leur donne le backend. Tout autre chemin est refusé : ce proxy ne doit pas
// ouvrir le reste du backend (documentation, anciens dossiers…).
const CAPTURE = /^snapshots\/[0-9a-f]{32}\.(jpg|jpeg|png|webp)$/;

export async function GET(req) {
  const token = req.cookies.get("access_token")?.value;
  if (!token) return new NextResponse("Session requise.", { status: 401 });

  const path = new URL(req.url).searchParams.get("path") || "";
  if (!CAPTURE.test(path)) return new NextResponse("Chemin invalide.", { status: 400 });

  try {
    const res = await fetch(`${BACKEND}/${path}`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
    });
    if (res.status === 401 || res.status === 403) {
      return new NextResponse("Session expirée.", { status: 401 });
    }
    if (!res.ok) return new NextResponse("Image introuvable.", { status: 404 });

    const buffer = await res.arrayBuffer();
    return new NextResponse(buffer, {
      headers: {
        "Content-Type": res.headers.get("content-type") || "image/jpeg",
        // Privé : une capture montre des personnes, aucun cache partagé ne la garde.
        "Cache-Control": "private, max-age=86400",
      },
    });
  } catch {
    return new NextResponse("Erreur serveur.", { status: 500 });
  }
}
