export class TodoList {
  #items = [];

  add(title) {
    if (!title || !title.trim()) throw new Error("title is required");
    const item = { id: this.#items.length + 1, title: title.trim(), done: false };
    this.#items.push(item);
    return item;
  }

  complete(id) {
    const item = this.#items.find((i) => i.id === id);
    if (!item) throw new Error(`todo ${id} not found`);
    item.done = true;
    return item;
  }

  pending() {
    return this.#items.filter((i) => !i.done);
  }
}
