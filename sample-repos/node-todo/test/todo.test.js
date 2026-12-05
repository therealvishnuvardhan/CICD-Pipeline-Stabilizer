import { test } from "node:test";
import assert from "node:assert/strict";
import { TodoList } from "../src/todo.js";

test("adds a todo", () => {
  const list = new TodoList();
  assert.deepEqual(list.add("  write tests "), { id: 1, title: "write tests", done: false });
});

test("rejects empty titles", () => {
  assert.throws(() => new TodoList().add("   "), /title is required/);
});

test("completes a todo", () => {
  const list = new TodoList();
  list.add("a");
  list.add("b");
  list.complete(1);
  assert.equal(list.pending().length, 1);
});
