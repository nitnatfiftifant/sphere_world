class_name InventorySlot
extends Resource

## Представляет одну ячейку инвентаря с предметом и его количеством.

@export var item: ItemData
@export var quantity: int = 1

func is_valid() -> bool:
	return item != null and quantity > 0

func get_total_weight() -> float:
	if item == null:
		return 0.0
	return item.weight * float(quantity)

func get_space_left() -> int:
	if item == null:
		return 0
	return item.max_stack - quantity
