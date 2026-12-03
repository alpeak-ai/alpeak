// The French words for the landing page scripts (signup.js, demo.js), loaded before them.
// Same shape as their English. House style: docs/translation/french.md, checked by
// services/api/tests/test_french_style.py.
(function () {
  var REST = { t: 'Repos', rest: true };
  var TRIP = { t: 'Déplacement', m: 'Jour de voyage', event: true, quiet: true };
  var CLIMB = { t: 'Escalade entre amis', m: 'Votre programme s’organise autour', event: true };
  var LATE = 'Vol retardé, arrivée à l’hôtel à 1 h du matin.';
  var TOAST = 'J’ai les avant-bras en compote depuis hier.';
  var CLIMB_AFTER = 'Logique après une journée au mur. Les tirages du jour sont remplacés par des développés et du gainage, et le rowing revient la semaine prochaine.';

  window.ALPEAK_TEXT = {
    signup: {
      invalid: 'Saisissez une adresse e-mail valide.',
      tooMany: 'Trop d’essais. Réessayez dans un moment.',
      later: 'Réessayez un peu plus tard.',
      ourSide: 'Un problème est survenu de notre côté. Réessayez un peu plus tard.',
      offline: 'Impossible de nous joindre. Vérifiez votre connexion et réessayez.',
      robot: 'Nous n’avons pas pu vérifier que vous n’êtes pas un robot. Réessayez.',
      busy: 'Les inscriptions sont momentanément indisponibles. Réessayez dans quelques jours.'
    },
    demo: {
      names: { mon: 'Lundi', tue: 'Mardi', wed: 'Mercredi', thu: 'Jeudi', fri: 'Vendredi', sat: 'Samedi', sun: 'Dimanche' },
      short: { mon: 'Lun.', tue: 'Mar.', wed: 'Mer.', thu: 'Jeu.', fri: 'Ven.', sat: 'Sam.', sun: 'Dim.' },
      base: {
        mon: { t: 'Bas du corps', m: '45 min', done: true }, tue: REST,
        wed: { t: 'Haut du corps', m: '45 min · avec rowing lourd' }, thu: REST,
        fri: { t: 'Bas du corps', m: '45 min' }, sat: REST, sun: REST
      },
      ui: {
        monday: 'Lundi', morning: '{day} matin', proposed: 'Changement proposé',
        waits: 'Rien ne bouge sans votre accord.', apply: 'Appliquer', applied: 'Appliqué ✓',
        again: 'Rejouer', workouts: function (n) { return n + (n > 1 ? ' séances' : ' séance'); }
      },
      scenarios: {
        travel: {
          label: 'Essayez : déplacement pro de mardi à jeudi. À l’hôtel :',
          group: 'Ce qu’il y a à l’hôtel',
          first: 'nothing',
          done: 'C’est fait. Bon voyage !',
          options: [
            { id: 'nothing', label: 'Rien', ask: 'Déplacement pro de mardi à jeudi. Rien à l’hôtel, juste ma chambre.',
              reply: 'Compris. Mercredi devient une séance de 25 minutes dans la chambre : pompes, rowing avec le sac à dos, squats bulgares et gainage. Mêmes muscles, sans équipement.',
              plan: { tue: TRIP, wed: { t: 'Séance en chambre', m: '25 min · sans équipement' }, thu: TRIP },
              after: 'wed', said: LATE,
              afterReply: 'Alors on fait court : 15 minutes, juste les pompes, les squats bulgares et le gainage. Vendredi reste comme prévu.',
              afterPlan: { wed: { t: 'Séance en chambre', m: '15 min · version courte' } } },
            { id: 'dumbbells', label: 'Haltères', ask: 'Déplacement pro de mardi à jeudi. Il y a quelques haltères à l’hôtel.',
              reply: 'Parfait. Le haut du corps de mercredi se fait aux haltères : développés, rowing à un bras et élévations, environ 40 minutes.',
              plan: { tue: TRIP, wed: { t: 'Haut du corps', m: '40 min · haltères de l’hôtel' }, thu: TRIP },
              after: 'wed', said: LATE,
              afterReply: 'Alors on fait court : 20 minutes, développés et rowing seulement. Vendredi reste comme prévu.',
              afterPlan: { wed: { t: 'Haut du corps', m: '20 min · version courte' } } },
            { id: 'gym', label: 'Petite salle', ask: 'Déplacement pro de mardi à jeudi. L’hôtel a une petite salle.',
              reply: 'Super, une petite salle suffit pour presque tout. Le haut du corps de mercredi est maintenu, avec des machines et des haltères à la place de la barre.',
              plan: { tue: TRIP, wed: { t: 'Haut du corps', m: '45 min · salle de l’hôtel' }, thu: TRIP },
              after: 'wed', said: LATE,
              afterReply: 'Alors on fait court : 25 minutes, seulement les exercices principaux. Vendredi reste comme prévu.',
              afterPlan: { wed: { t: 'Haut du corps', m: '25 min · version courte' } } }
          ]
        },
        bouldering: {
          label: 'Essayez : sortie escalade entre amis le',
          group: 'Choisissez le jour',
          first: 'wed',
          done: 'C’est fait. Bonne grimpe !',
          options: [
            { id: 'tue', label: 'Mar.', ask: 'Je vais grimper avec des amis mardi.',
              reply: 'Bonne idée. Le haut du corps tombe le lendemain : je le garde, mais sans le rowing lourd. Vos mains auront besoin de souffler.',
              plan: { tue: CLIMB, wed: { t: 'Haut du corps', m: '45 min · tirages plus légers' } },
              after: 'wed', said: TOAST, afterReply: CLIMB_AFTER,
              afterPlan: { wed: { t: 'Haut du corps', m: '40 min · développés et gainage' } } },
            { id: 'wed', label: 'Mer.', ask: 'Je vais grimper avec des amis mercredi.',
              reply: 'Bonne idée. L’escalade sollicite beaucoup les mains et le dos, alors je décale le haut du corps à jeudi, sans le rowing lourd.',
              plan: { wed: CLIMB, thu: { t: 'Haut du corps', m: '45 min · tirages plus légers' } },
              after: 'thu', said: TOAST, afterReply: CLIMB_AFTER,
              afterPlan: { thu: { t: 'Haut du corps', m: '40 min · développés et gainage' } } },
            { id: 'thu', label: 'Jeu.', ask: 'Je vais grimper avec des amis jeudi.',
              reply: 'Bonne idée. Je garde le haut du corps de mercredi, mais sans le rowing lourd, pour que vos bras soient frais au mur.',
              plan: { wed: { t: 'Haut du corps', m: '40 min · sans rowing lourd' }, thu: CLIMB },
              after: 'fri', said: TOAST,
              afterReply: 'Ça tombe bien, aujourd’hui c’est les jambes. J’ai remplacé le soulevé de terre par du hip thrust, pour que vos mains se reposent aussi.',
              afterPlan: { fri: { t: 'Bas du corps', m: '45 min · mains au repos' } } },
            { id: 'sat', label: 'Sam.', ask: 'Je vais grimper avec des amis samedi.',
              reply: 'Bonne idée. Rien d’autre à déplacer : les jambes du vendredi ne gêneront pas, et dimanche reste un jour de repos pour récupérer.',
              plan: { sat: CLIMB },
              after: 'sun', said: TOAST,
              afterReply: 'C’est justement le jour pour ça. Lundi, c’est le bas du corps : vos bras ont encore un jour de repos. Rien à changer.',
              afterPlan: {} }
          ]
        }
      }
    }
  };
})();
