// The topics of the Link Requirements tab: a topic's view key, and the topic a stored group gives
// its requirements. The split, the order and a topic's Approve are tested through the core's state
// in linkingCore.test.ts, where they act.
//
// What no test here reaches: the page.

import assert from "node:assert/strict";
import { test } from "node:test";

import { topicLinkingState } from "./linkingTestSupport";
import { elementTopics, groupTopic, openTopics, topicKey, topicOfView } from "./linkingTopics";

const BIG = "swc:Big";

test("a topic's view key holds the element and the topic apart; any other view names none", () => {
  assert.deepEqual(topicOfView(topicKey(BIG, "Alarms")), { label: BIG, topic: "Alarms" });
  assert.deepEqual(topicOfView(topicKey(BIG, null)), { label: BIG, topic: null });
  assert.equal(topicOfView(BIG), null);
});

test("a stored topic reading Other, case and white space folded, is Other itself, never a second one", () => {
  const state = topicLinkingState([
    ["Faults", 30],
    [" oTHER ", 10],
    [null, 11],
  ]);
  assert.deepEqual(elementTopics(state.docs[0], BIG), ["Faults", null]);
  assert.deepEqual(openTopics(state.docs[0], BIG), [
    ["Faults", 30],
    [null, 21],
  ]);
});

test("a group of no element gives its requirements no topic, as Python saves none", () => {
  assert.equal(groupTopic({ target: null, reason: "r", topic: "Headings" }), null);
  const target = { kind: "swc", owner: null, name: "Big" };
  assert.equal(groupTopic({ target, reason: "r", topic: "Headings" }), "Headings");
  assert.equal(groupTopic({ target, reason: "r" }), null);
});

test("a topic folds to Other as Python folds it: the ends' white space of any kind, and case", () => {
  const target = { kind: "swc", owner: null, name: "Big" };
  for (const topic of ["\u00a0OTHER\u3000", "\tother ", "Other"]) {
    assert.equal(groupTopic({ target, reason: "r", topic }), null, JSON.stringify(topic));
  }
  for (const topic of ["Others", "oth er", "Other faults"]) {
    assert.equal(groupTopic({ target, reason: "r", topic }), topic, topic);
  }
});
