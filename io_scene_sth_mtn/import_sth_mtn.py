import bpy
import math
from mathutils import Matrix, Vector
from os import path
from . types.mtn import Mtn

POSEDATA_PREFIX = 'pose.bones["%s"].'


def invalid_active_object(self, context):
    self.layout.label(text='You need to select the bon_root object to import animation')


def get_bon_rest(pose_bone):
    bon_rest = pose_bone['Bon Rest']

    if bpy.app.version < (5, 0, 0):
        return bon_rest.copy()

    return Matrix([bon_rest[i*4:(i+1)*4] for i in range(4)])


def add_pose_keyframe(curves, frame, values):
    for i, c in enumerate(curves):
        c.keyframe_points.add(1)
        c.keyframe_points[-1].co = frame, values[i]
        c.keyframe_points[-1].interpolation = 'LINEAR'


def tangent_to_handle(tangent):
    angle = math.atan(tangent)
    return math.cos(angle), math.sin(angle)


def clamp_handle(handle_x, handle_y, key_val, other_val, is_left):
    # Keep the handle's vertical position within the adjacent keys' value range
    # so the Bezier segment cannot overshoot them.
    lo, hi = (key_val, other_val) if key_val <= other_val else (other_val, key_val)
    handle_pos = key_val - handle_y if is_left else key_val + handle_y
    clamped_pos = min(max(handle_pos, lo), hi)
    new_y = key_val - clamped_pos if is_left else clamped_pos - key_val
    if new_y == handle_y:
        return handle_x, handle_y, False

    new_y = max(-1.0, min(1.0, new_y))
    new_x = math.sqrt(max(0.0, 1.0 - new_y * new_y))
    return new_x, new_y, True


def add_mtn_keyframe(curve, frame, val, tan1, tan2, prev_val=None, next_val=None,
                     enable_handle_clamping=True):
    curve.keyframe_points.add(1)
    kf = curve.keyframe_points[-1]
    kf.co = frame, val
    kf.interpolation = 'BEZIER'

    handle_l_x, handle_l_y = tangent_to_handle(tan1)
    if tan2 is None:
        handle_r_x, handle_r_y = handle_l_x, handle_l_y
    else:
        handle_r_x, handle_r_y = tangent_to_handle(tan2)

    clamped_l = clamped_r = False
    if enable_handle_clamping and prev_val is not None:
        handle_l_x, handle_l_y, clamped_l = clamp_handle(
            handle_l_x, handle_l_y, val, prev_val, True)
    if enable_handle_clamping and next_val is not None:
        handle_r_x, handle_r_y, clamped_r = clamp_handle(
            handle_r_x, handle_r_y, val, next_val, False)

    if tan2 is None and not clamped_l and not clamped_r:
        kf.handle_left_type = 'ALIGNED'
        kf.handle_right_type = 'ALIGNED'
    else:
        kf.handle_left_type = 'FREE'
        kf.handle_right_type = 'FREE'

    kf.handle_left = frame - handle_l_x, val - handle_l_y
    kf.handle_right = frame + handle_r_x, val + handle_r_y


# TODO: socket scale
def create_baked_action(context, arm_obj):
    act = bpy.data.actions.new('baked_action')
    curves = ([], [], [])

    if bpy.app.version < (4, 4, 0):
        action_fcurves = act.fcurves
        action_groups = act.groups

    else:
        slot = act.slots.new(id_type='OBJECT', name='MTN')

        layer = act.layers.new('Layer')
        strip = layer.strips.new(type='KEYFRAME')
        channelbag = strip.channelbag(slot, ensure=True)

        action_fcurves = channelbag.fcurves
        action_groups = channelbag.groups

    for bone in arm_obj.pose.bones:
        g = action_groups.new(name=bone.name)
        cl = [action_fcurves.new(data_path=(POSEDATA_PREFIX % bone.name) + 'location', index=i) for i in range(3)]
        cr = [action_fcurves.new(data_path=(POSEDATA_PREFIX % bone.name) + 'rotation_quaternion', index=i) for i in range(4)]
        cs = [action_fcurves.new(data_path=(POSEDATA_PREFIX % bone.name) + 'scale', index=i) for i in range(3)]

        for c in cl:
            c.group = g

        for c in cr:
            c.group = g

        for c in cs:
            c.group = g

        curves[0].append(cl)
        curves[1].append(cr)
        curves[2].append(cs)
        bone.rotation_mode = 'QUATERNION'

    old_frame = context.scene.frame_current
    frame_start = context.scene.frame_start
    frame_end = context.scene.frame_end

    last_trans = [[None, None, None] for b in range(len(arm_obj.pose.bones))]

    for frame in range(frame_start, frame_end + 1):
        context.scene.frame_set(frame)
        for b, bone in enumerate(arm_obj.pose.bones):
            arm_bone = arm_obj.data.bones[bone.name]
            mat, local_mat = bone.matrix, arm_bone.matrix_local
            if bone.parent:
                mat = bone.parent.matrix.inverted_safe() @ mat
                local_mat = arm_bone.parent.matrix_local.inverted_safe() @ local_mat

            trans_mat = local_mat.inverted_safe() @ mat
            trans = trans_mat.to_translation(), trans_mat.to_quaternion(), trans_mat.to_scale()

            for t in range(3):
                val = trans[t]
                if val != last_trans[b][t] or frame == frame_end:
                    add_pose_keyframe(curves[t][b], frame, val)
                    last_trans[b][t] = val

    context.scene.frame_set(old_frame)
    return act


def create_mtn_action(root_obj, mtn: Mtn, enable_handle_clamping=False):
    act = bpy.data.actions.new('action')

    if bpy.app.version < (4, 4, 0):
        action_fcurves = act.fcurves
        action_groups = act.groups

    else:
        slot = act.slots.new(id_type='OBJECT', name='MTN')

        layer = act.layers.new('Layer')
        strip = layer.strips.new(type='KEYFRAME')
        channelbag = strip.channelbag(slot, ensure=True)

        action_fcurves = channelbag.fcurves
        action_groups = channelbag.groups

    pose_bones = [bone for bone in root_obj.pose.bones if 'Bon Rest' in bone]

    for b, bone in enumerate(pose_bones[:len(mtn.bone_motions)]):
        bone.rotation_mode = 'XYZ'
        bone['Bon Scale'] = Vector((1.0, 1.0, 1.0))
        bone.matrix = get_bon_rest(bone)

        curves = [action_fcurves.new(data_path=(POSEDATA_PREFIX % bone.name) + '["Bon Scale"]', index=i) for i in range(3)]
        curves += [action_fcurves.new(data_path=(POSEDATA_PREFIX % bone.name) + 'location', index=i) for i in range(3)]
        curves += [action_fcurves.new(data_path=(POSEDATA_PREFIX % bone.name) + 'rotation_euler', index=i) for i in range(3)]
        curves += [action_fcurves.new(data_path=(POSEDATA_PREFIX % bone.name) + 'scale', index=i) for i in range(3)]

        group = action_groups.new(name=bone.name)
        for c in curves:
            c.group = group

        keyframes_by_curve = {}
        for kf in mtn.bone_motions[b].keyframes:
            keyframes_by_curve.setdefault(kf.key_type, []).append(kf)

        for key_type, keyframes in keyframes_by_curve.items():
            keyframes.sort(key=lambda kf: kf.time)
            for i, kf in enumerate(keyframes):
                tan2 = kf.tan2 if kf.tan_type < 2 else None
                prev_val = keyframes[i - 1].val if i > 0 else None
                next_val = keyframes[i + 1].val if i + 1 < len(keyframes) else None
                add_mtn_keyframe(
                    curves[key_type], kf.time, kf.val, kf.tan1, tan2, prev_val, next_val,
                    enable_handle_clamping=enable_handle_clamping)

    return act


def load(context, filepath, bake_action, enable_handle_clamping=False):
    root_obj = context.view_layer.objects.active
    if not root_obj or type(root_obj.data) != bpy.types.Armature or 'bon_model_name' not in root_obj:
        context.window_manager.popup_menu(invalid_active_object, title='Error', icon='ERROR')
        return {'CANCELLED'}

    animation_data = root_obj.animation_data
    if not animation_data:
        animation_data = root_obj.animation_data_create()

    filename = path.basename(filepath)
    mtn = Mtn.load(filepath)
    act = create_mtn_action(root_obj, mtn, enable_handle_clamping)
    act.name = filename
    animation_data.action = act

    if bpy.app.version >= (4, 4, 0):
        animation_data.action_slot = act.slots[-1]

    context.scene.frame_start = 0
    context.scene.frame_end = mtn.duration

    if bake_action:
        arm_obj = root_obj.parent
        act = create_baked_action(context, arm_obj)
        act.name = 'baked_' + filename
        arm_obj.animation_data_create().action = act

        if bpy.app.version >= (4, 4, 0):
            arm_obj.animation_data.action_slot = act.slots[-1]


    return {'FINISHED'}
