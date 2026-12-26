class_name Inventory
extends RefCounted

## Простой инвентарь: список стаков + вес. Без UI.

signal changed

var _stacks: Array[Dictionary] = [] ## { "item": ItemData, "quantity": int }
var max_weight: float = 40.0


func get_stacks() -> Array[Dictionary]:
	return _stacks.duplicate()


func get_weight() -> float:
	var total := 0.0
	for stack in _stacks:
		var item: ItemData = stack.get("item")
		var qty: int = int(stack.get("quantity", 0))
		if item != null:
			total += item.weight * qty
	return total


func can_add(item: ItemData, quantity: int = 1) -> bool:
	if item == null or quantity <= 0:
		return false
	return get_weight() + item.weight * quantity <= max_weight + 0.0001


func add_item(item: ItemData, quantity: int = 1) -> bool:
	if not can_add(item, quantity):
		return false

	var remaining := quantity
	if item.max_stack > 1:
		for stack in _stacks:
			if stack.get("item") == item:
				var space: int = item.max_stack - int(stack.get("quantity", 0))
				if space > 0:
					var add_qty: int = mini(space, remaining)
					stack["quantity"] = int(stack["quantity"]) + add_qty
					remaining -= add_qty
					if remaining <= 0:
						changed.emit()
						return true

	while remaining > 0:
		var chunk: int = mini(item.max_stack, remaining)
		_stacks.append({"item": item, "quantity": chunk})
		remaining -= chunk

	changed.emit()
	return true


func remove_item(item: ItemData, quantity: int = 1) -> bool:
	if item == null or quantity <= 0:
		return false

	var remaining := quantity
	var i := _stacks.size() - 1
	while i >= 0 and remaining > 0:
		var stack: Dictionary = _stacks[i]
		if stack.get("item") == item:
			var qty: int = int(stack.get("quantity", 0))
			var take: int = mini(qty, remaining)
			qty -= take
			remaining -= take
			if qty <= 0:
				_stacks.remove_at(i)
			else:
				stack["quantity"] = qty
		i -= 1

	if remaining < quantity:
		changed.emit()
	return remaining == 0


func count_item(item: ItemData) -> int:
	var total := 0
	for stack in _stacks:
		if stack.get("item") == item:
			total += int(stack.get("quantity", 0))
	return total


func debug_lines() -> PackedStringArray:
	var lines: PackedStringArray = []
	lines.append("--- Inventory (%d stacks) weight %.1f/%.1f ---" % [
		_stacks.size(), get_weight(), max_weight
	])
	if _stacks.is_empty():
		lines.append("  (пусто)")
	else:
		for stack in _stacks:
			var item: ItemData = stack.get("item")
			var qty: int = int(stack.get("quantity", 0))
			if item == null:
				lines.append("  [x%d] <null item>" % qty)
			else:
				var tag := ""
				if item.is_collectible():
					tag = " [collectible +%d SP]" % item.grants_skill_points
				lines.append("  [x%d] %s%s" % [qty, item.display_name, tag])
	return lines
