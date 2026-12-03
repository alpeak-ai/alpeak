// The French words for the landing page scripts (signup.js, demo.js), loaded before them.
// Same shape as their English. House style: docs/translation/french.md, checked by
// services/api/tests/test_french_style.py.
(function () {
  var REST = { t: 'Repos', rest: true };
  var TRIP = { t: 'Déplacement', m: 'Jour de voyage', event: true, quiet: true };
  var CLIMB = { t: 'Escalade entre amis', m: 'Le plan s’organise autour', event: true };
  var LATE = 'Vol en retard, arrivée à l’hôtel à 1 h du matin.';
  var TOAST = 'J’ai les avant-bras en compote depuis hier.';
  var CLIMB_AFTER = 'Normal après une journée de grimpe. Je remplace les tirages du jour par des développés et du gainage, le rowing reviendra la semaine prochaine.';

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
          label: 'Par exemple : un déplacement de mardi à jeudi. À l’hôtel :',
          group: 'Ce qu’il y a à l’hôtel',
          first: 'nothing',
          done: 'C’est fait. Bon voyage !',
          options: [
            { id: 'nothing', label: 'Rien', ask: 'Je suis en déplacement de mardi à jeudi. À l’hôtel, rien, juste ma chambre.',
              reply: 'OK. Mercredi, je vous prévois 25 minutes dans la chambre : pompes, rowing avec votre sac à dos, squats bulgares et gainage. Mêmes muscles, zéro matériel.',
              plan: { tue: TRIP, wed: { t: 'Séance en chambre', m: '25 min · sans matériel' }, thu: TRIP },
              after: 'wed', said: LATE,
              afterReply: 'Alors on fait court : 15 minutes, pompes, squats bulgares et gainage, c’est tout. Vendredi ne bouge pas.',
              afterPlan: { wed: { t: 'Séance en chambre', m: '15 min · version courte' } } },
            { id: 'dumbbells', label: 'Haltères', ask: 'Je suis en déplacement de mardi à jeudi. Il y a quelques haltères à l’hôtel.',
              reply: 'Parfait. Mercredi, haut du corps aux haltères : développés, rowing à un bras et élévations, environ 40 minutes.',
              plan: { tue: TRIP, wed: { t: 'Haut du corps', m: '40 min · haltères de l’hôtel' }, thu: TRIP },
              after: 'wed', said: LATE,
              afterReply: 'Alors on fait court : 20 minutes, développés et rowing, c’est tout. Vendredi ne bouge pas.',
              afterPlan: { wed: { t: 'Haut du corps', m: '20 min · version courte' } } },
            { id: 'gym', label: 'Petite salle', ask: 'Je suis en déplacement de mardi à jeudi. L’hôtel a une petite salle de sport.',
              reply: 'Super, une petite salle suffit largement. Je garde le haut du corps mercredi, avec machines et haltères à la place de la barre.',
              plan: { tue: TRIP, wed: { t: 'Haut du corps', m: '45 min · salle de l’hôtel' }, thu: TRIP },
              after: 'wed', said: LATE,
              afterReply: 'Alors on fait court : 25 minutes, uniquement les exercices principaux. Vendredi ne bouge pas.',
              afterPlan: { wed: { t: 'Haut du corps', m: '25 min · version courte' } } }
          ]
        },
        bouldering: {
          label: 'Par exemple : une sortie escalade entre amis le',
          group: 'Choisissez le jour',
          first: 'wed',
          done: 'C’est fait. Bonne grimpe !',
          options: [
            { id: 'tue', label: 'Mar.', ask: 'Je vais grimper avec des potes mardi.',
              reply: 'Bonne idée ! Le haut du corps tombe le lendemain : je le garde, mais sans le rowing lourd. Vos avant-bras vont avoir besoin de souffler.',
              plan: { tue: CLIMB, wed: { t: 'Haut du corps', m: '45 min · tirages plus légers' } },
              after: 'wed', said: TOAST, afterReply: CLIMB_AFTER,
              afterPlan: { wed: { t: 'Haut du corps', m: '40 min · développés et gainage' } } },
            { id: 'wed', label: 'Mer.', ask: 'Je vais grimper avec des potes mercredi.',
              reply: 'Bonne idée ! La grimpe sollicite beaucoup les mains et le dos, donc je décale le haut du corps à jeudi, sans le rowing lourd.',
              plan: { wed: CLIMB, thu: { t: 'Haut du corps', m: '45 min · tirages plus légers' } },
              after: 'thu', said: TOAST, afterReply: CLIMB_AFTER,
              afterPlan: { thu: { t: 'Haut du corps', m: '40 min · développés et gainage' } } },
            { id: 'thu', label: 'Jeu.', ask: 'Je vais grimper avec des potes jeudi.',
              reply: 'Bonne idée ! Je garde le haut du corps mercredi, mais sans rowing lourd, pour que vous ayez des bras frais jeudi.',
              plan: { wed: { t: 'Haut du corps', m: '40 min · sans rowing lourd' }, thu: CLIMB },
              after: 'fri', said: TOAST,
              afterReply: 'Ça tombe bien, aujourd’hui c’est jambes. Je remplace le soulevé de terre par du hip thrust, pour laisser vos mains tranquilles.',
              afterPlan: { fri: { t: 'Bas du corps', m: '45 min · mains au repos' } } },
            { id: 'sat', label: 'Sam.', ask: 'Je vais grimper avec des potes samedi.',
              reply: 'Bonne idée ! Rien à déplacer : les jambes du vendredi ne gêneront pas, et dimanche reste un jour de repos.',
              plan: { sat: CLIMB },
              after: 'sun', said: TOAST,
              afterReply: 'C’est fait pour ça, un dimanche. Lundi, c’est jambes : vos bras ont encore un jour de répit. Rien à changer.',
              afterPlan: {} }
          ]
        }
      }
    }
  };
})();
