// Infrastructure Railway du backend (remplace railway.json, déprécié : les nouveaux services ne le lisent plus).
//   railway config plan    → aperçu des changements, sans rien modifier
//   railway config apply   → applique (demande confirmation)
// Les SECRETS ne sont jamais écrits ici : ils sont saisis avec `railway variables --set` et déclarés
// `preserve()` (Railway garde la valeur déjà enregistrée).
import { defineRailway, github, preserve, project, service } from "railway/iac";

const REPO = "laboumarcleon2-byte/iai-elections-api";
const SITE = "https://iai-togo-elections.vercel.app";
// Europe (Amsterdam), au plus près de la base Neon (Londres).
const REGION = { "europe-west4": 1 };

export default defineRailway(() => {
  const api = service("iai-elections-api", {
    source: github(REPO, { branch: "main" }),
    replicas: REGION,
    deploy: {
      // Migrations Alembic avant chaque mise en ligne : en cas d'échec, l'ancienne version reste en service.
      preDeployCommand: ["alembic upgrade head"],
      // --no-proxy-headers : l'adresse du visiteur vient de x-client-ip (relais signé) ou de x-real-ip
      // (posé par Railway), jamais de X-Forwarded-For que n'importe quel client peut écrire.
      startCommand: "uvicorn app.main:app --host 0.0.0.0 --port $PORT --no-proxy-headers",
      healthcheckPath: "/api/sante",
      healthcheckTimeout: 60,
      restartPolicyType: "ON_FAILURE",
      restartPolicyMaxRetries: 5,
    },
    env: {
      ENVIRONMENT: "production",
      FRONTEND_URL: SITE,
      CORS_ORIGINS: JSON.stringify([SITE]),
      // Brevo gratuit : 300 e-mails par jour. Les invitations s'arrêtent à cette limite et reprennent le lendemain.
      MAIL_DAILY_LIMIT: "290",
      // Une seule copie de l'API sur Railway : 20 + 20 connexions à la base (5 + 5 par défaut, adapté à Vercel).
      // Simulation de charge du 08/12/2026 : 5 + 5 saturait au pic (QueuePool), 20 + 20 sans erreur serveur.
      DB_POOL_SIZE: "20",
      DB_MAX_OVERFLOW: "20",
      // Secrets (saisis avec la CLI, jamais dans Git). Railway bloque le SMTP hors offre Pro :
      // les e-mails partent par l'API HTTPS de Brevo (BREVO_API_KEY), le SMTP ne sert qu'en local.
      DATABASE_URL: preserve(),
      DATABASE_URL_DIRECT: preserve(),
      SESSION_SECRET: preserve(),
      RELAY_SECRET: preserve(),
      CRON_SECRET: preserve(),
      SMTP_HOST: preserve(),
      SMTP_PORT: preserve(),
      SMTP_USER: preserve(),
      SMTP_PASSWORD: preserve(),
      MAIL_FROM: preserve(),
      BREVO_API_KEY: preserve(),
    },
  });

  // Tâches planifiées : un service qui démarre à l'heure dite, appelle l'API puis s'arrête.
  const tache = (name: string, schedule: string, task: string) =>
    service(name, {
      source: github(REPO, { branch: "main" }),
      replicas: REGION,
      deploy: {
        startCommand: `python scripts/tache_planifiee.py ${task}`,
        cronSchedule: schedule,
        restartPolicyType: "NEVER",
      },
      env: {
        API_PUBLIC_URL: api.env.RAILWAY_PUBLIC_DOMAIN,
        CRON_SECRET: api.env.CRON_SECRET,
      },
    });

  return project("skillful-embrace", {
    resources: [
      api,
      tache("cron-relance", "0 7 * * *", "relance-invitations"), // 7 h UTC : relance des invitations en erreur
      tache("cron-conservation", "0 3 * * *", "conservation"), // 3 h UTC : conservation des données
    ],
  });
});
