// The reserved .test pair is reachable only inside the owned, isolated transport proof.
/** @param {string | undefined} front */
module.exports.requesterBackendFor = function requesterBackendFor(front) {
  if (front === "https://app.nicoaudit.com") return "https://nico-production-690a.up.railway.app";
  if (front === "https://nico.front.test") return "https://nico.back.test";
};
