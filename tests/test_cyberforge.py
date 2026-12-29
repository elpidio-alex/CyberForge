"""
Tests CyberForge — sur une base temporaire, jamais sur cyberforge.db.
Lancement, depuis la racine du projet : python -m unittest discover tests
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import auth
import db
import ids
import parser as wireshark

ENTETE = "No.     Time           Source        Destination   Protocol Length Info\n"


def ligne(n, info, t=None, src="10.0.0.5", dst="10.0.0.9", proto="TCP", taille=60):
    t = n / 1000 if t is None else t
    return f"{n}   {t:.6f}   {src}   {dst}   {proto}   {taille}   {info}\n"


def analyser(lignes):
    with tempfile.TemporaryDirectory() as d:
        fichier = Path(d) / "capture.txt"
        fichier.write_text(ENTETE + "".join(lignes), encoding="utf-8")
        paquets = wireshark.parser_fichier(str(fichier))
    return paquets, [a["type_alerte"] for a in ids.analyser_capture(paquets)]


class TestParser(unittest.TestCase):
    def test_ports_lus_dans_info(self):
        for info, attendu in (
            ("40000 → 22 [SYN] Seq=0 Win=1024", (40000, 22, {"SYN"})),
            ("40000 > 22 [SYN, ACK] Seq=0", (40000, 22, {"SYN", "ACK"})),
            ("40000->22 [FIN] Seq=0", (40000, 22, {"FIN"})),
            ("[TCP Retransmission] 40000 → 22 [SYN] Seq=0", (40000, 22, {"SYN"})),
            ("5353 → 5353 Len=40", (5353, 5353, None)),
            ("51000 → https [SYN] Seq=0", (51000, 443, {"SYN"})),
            ("Standard query 0x1 A exemple.fr", (None, None, None)),
            ("99999 → 22 [SYN]", (None, None, None)),
        ):
            self.assertEqual(wireshark._extraire_ports_info(info, "TCP"), attendu, info)

    def test_lignes_hexadecimales_et_dates(self):
        paquets, _ = analyser([
            ligne(1, "40000 → 22 [SYN]"),
            "0000  ff ff ff ff ff ff 00 11 22 33 44 55 08 00 45 00\n",
            "2 2026-07-14 10:00:00.123 10.0.0.5 10.0.0.9 TCP 60 40000 → 22 [ACK]\n",
        ])
        self.assertEqual([p["numero"] for p in paquets], [1, 2])
        self.assertEqual(paquets[1]["ip_src"], "10.0.0.5")


class TestIDS(unittest.TestCase):
    def test_scan_et_force_brute(self):
        _, types = analyser([ligne(p, f"40000 → {p} [SYN]") for p in range(1000, 1100)])
        self.assertEqual(types, ["SCAN_PORTS"])
        _, types = analyser([ligne(i, f"{40000 + i} → 22 [SYN]") for i in range(1, 30)])
        self.assertEqual(types, ["ACCES_PORT_SENSIBLE"])

    def test_trafic_normal_sans_alerte(self):
        reponses = [ligne(i, f"443 → {50000 + i} [SYN, ACK]", src="1.1.1.1") for i in range(1, 100)]
        session_ssh = [ligne(i, "40000 → 22 [ACK]") for i in range(1, 200)]
        dns = [ligne(i, f"53 → {50000 + i} Len=80", proto="UDP", src="8.8.8.8") for i in range(1, 100)]
        for capture in (reponses, session_ssh, dns):
            self.assertEqual(analyser(capture)[1], [])

    def test_flood_selon_le_temps(self):
        seuil = ids.SEUIL_PAQUETS_PAR_IP
        info = "40000 → 9999 [ACK]"
        self.assertEqual(analyser([ligne(i, info, t=i) for i in range(1, seuil * 3)])[1], [])
        self.assertEqual(analyser([ligne(i, info) for i in range(1, seuil * 3)])[1], ["FLOOD_DOS"])

    def test_paquets_volumineux_regroupes(self):
        lignes = [ligne(i, "40000 → 9999 [ACK]", taille=20000) for i in range(1, 50)]
        self.assertEqual(analyser(lignes)[1], ["PAQUET_VOLUMINEUX"])


class TestBase(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        ancien = db.DB_PATH
        self.addCleanup(setattr, db, "DB_PATH", ancien)
        db.DB_PATH = str(Path(dossier.name) / "test.db")
        db.initialiser_bd()
        self.assertTrue(auth.inscrire_utilisateur("A", "B", "a@x.fr", "secret1")[0])
        self.user = db.obtenir_utilisateur_par_email("a@x.fr")

    def test_inscription(self):
        self.assertFalse(auth.inscrire_utilisateur("A", "B", " A@x.fr ", "secret1")[0])
        self.assertFalse(auth.inscrire_utilisateur("A", "B", "invalide", "secret1")[0])
        self.assertFalse(auth.inscrire_utilisateur("A", "B", "b@x.fr", "é" * 40)[0])

    def test_connexion_sans_reveler_les_comptes(self):
        self.assertTrue(auth.connecter_utilisateur("A@X.fr", "secret1")[0])
        inconnu = auth.connecter_utilisateur("zz@x.fr", "secret1")
        self.assertEqual(inconnu, auth.connecter_utilisateur("a@x.fr", "mauvais"))

    def test_email_deja_pris_a_la_modification(self):
        auth.inscrire_utilisateur("C", "D", "c@x.fr", "secret1")
        self.assertFalse(auth.modifier_profil(self.user["id"], "A", "B", "c@x.fr")[0])

    def test_alertes_triees_et_compte_supprime(self):
        capture = db.creer_capture(self.user["id"], "f.txt")
        db.inserer_alertes([(capture, "T", c, "", "", "", "") for c in ("FAIBLE", "HAUTE", "MOYENNE")])
        self.assertEqual([a["criticite"] for a in db.obtenir_alertes(capture)],
                         ["HAUTE", "MOYENNE", "FAIBLE"])
        self.assertEqual(db.compter_alertes_utilisateur(self.user["id"])["HAUTE"], 1)
        db.ajouter_historique(self.user["id"], "X")
        db.supprimer_utilisateur(self.user["id"])
        self.assertIsNone(db.obtenir_utilisateur_par_id(self.user["id"]))
        self.assertEqual(db.obtenir_alertes(capture), [])


if __name__ == "__main__":
    unittest.main()
