class_name Inventory
extends Resource

## Менеджер инвентаря персонажа. Управляет предметами, весом и стаками.

@export var slots: Array[InventorySlot] = []
@export var max_weight: float = 50.0

signal inventory_changed
signal weight_changed

func get_current_weight() -> float:
	var total := 0.0
	for slot in slots:
		if slot.is_valid():
			total += slot.get_total_weight()
	return total

func is_overencumbered() -> bool:
	return get_current_weight() > max_weight

## Пытается добавить предмет. Возвращает true, если удалось добавить всё количество.
func add_item(item: ItemData, quantity: int = 1) -> bool:
	if item == null or quantity <= 0:
		return false

	# 1. Проверка веса перед добавлением
	var added_weight = item.weight * float(quantity)
	if get_current_weight() + added_weight > max_weight:
		return false # Можно заменить на добавление части предмета, но для простоты пока отказ

	# 2. Попытка добавить в существующие стаки
	var remaining_qty := quantity
	for slot in slots:
		if slot.item == item and slot.quantity < item.max_stack:
			var space := slot.get_space_left()
			var add_amount := mini(space, remaining_qty)
			slot.quantity += add_amount
			remaining_qty -= add_amount
			
			if remaining_qty <= 0:
				_inventory_updated()
				return true

	# 3. Если осталось количество, создаем новые слоты
	while remaining_qty > 0:
		var new_slot := InventorySlot.new()
		new_slot.item = item
		var add_amount := mini(remaining_qty, item.max_stack)
		new_slot.quantity = add_amount
		slots.append(new_slot)
		remaining_qty -= add_amount

	_inventory_updated()
	return true

## Удаляет предмет из инвентаря (например, при использовании).
func remove_item(item: ItemData, quantity: int = 1) -> bool:
	if item == null or quantity <= 0:
		return false

	var remaining_to_remove := quantity
	# Используем обратный цикл или копию массива, чтобы безопасно удалять элементы
	for i in range(slots.size() - 1, -1, -1):
		var slot := slots[i]
		if slot.item == item:
			var remove_amount := mini(slot.quantity, remaining_to_remove)
			slot.quantity -= remove_amount
			remaining_to_remove -= remove_amount
			
			if slot.quantity <= 0:
				slots.remove_at(i)
				
			if remaining_to_remove <= 0:
				_inventory_updated()
				return true
	
	return false

func _inventory_updated() -> void:
	inventory_changed.emit()
	weight_changed.emit()

## Форматирует вывод для вашего debug_dump() в CharacterSheet
func debug_lines() -> Array[String]:
	var lines: Array[String] = []
	lines.append("--- Инвентарь (%.1f / %.1f кг) ---" % [get_current_weight(), max_weight])
	
	if slots.is_empty():
		lines.append("  (Пусто)")
	else:
		for slot in slots:
			if slot.is_valid():
				var sp_text := ""
				if slot.item.grants_skill_points > 0:
					sp_text = " [+%d SP]" % slot.item.grants_skill_points
				
				lines.append("  - %s x%d (%.1f кг)%s" % [
					slot.item.display_name, 
					slot.quantity, 
					slot.get_total_weight(),
					sp_text
				])
	
	return lines
