SphereWorld controller patch

Replace these two files in the local project:
- gravity/gravity_character.gd
- code/character_controller.gd

No GitHub files were changed.

Root fix:
GravityCharacter._align_to_up() previously computed the right vector as
    target_up.cross(new_forward)
That produces a left-handed basis for the standard forward=-Z / up=+Y case.
The correct order is
    forward.cross(target_up)
The updated script also repairs a mirrored basis from an already-running old
session before converting it to a quaternion.

Camera pitch is now explicitly applied in the character's local space around
Vector3.RIGHT. Positive pitch points the camera upward.

Runtime testing in Godot has not been performed in this environment.
