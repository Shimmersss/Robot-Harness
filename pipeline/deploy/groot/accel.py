"""GR00T N1.7 推理加速开关。都不改权重、输入和去噪步数；依据和达标标准见 docs/GR00T-N1.7-推理优化计划.md。

每个函数改动一个已加载的 Gr00tPolicy，互相独立，可以叠加。按 transformers 4.57.3 的 Qwen3-VL 和
上位机 gr00t-source 的 AlternateVLDiT 编写，遇到结构或形状不符时报错或退回原路径，不会静默算错。
"""

from __future__ import annotations

import torch
import torch.nn.functional as F


def limit_threads(intra: int) -> None:
    """限制 CPU 线程。要在加载模型前调用。容器限 8 核，而 PyTorch 默认按 12 核开线程。"""
    torch.set_num_threads(intra)
    torch.set_num_interop_threads(1)
    try:
        import cv2

        cv2.setNumThreads(min(intra, 2))
    except ImportError:
        pass


def linear_vision_patch(policy) -> None:
    """用图像块卷积的原有权重做线性投影，绕开没有 cuDNN 时极慢的 Conv3d。"""
    projection = policy.model.backbone.model.visual.patch_embed.proj
    if not isinstance(projection, torch.nn.Conv3d):
        raise ValueError("图像块投影需要 Conv3d")
    if (projection.groups != 1 or projection.padding != (0, 0, 0)
            or projection.dilation != (1, 1, 1) or projection.stride != projection.kernel_size):
        raise ValueError("图像块投影需要无填充、不重叠的卷积")

    original = projection.forward
    weight = projection.weight.detach().flatten(1).contiguous()

    def project(patches):
        if patches.ndim != 5 or tuple(patches.shape[2:]) != projection.kernel_size:
            return original(patches)
        features = F.linear(patches.flatten(1), weight, projection.bias)
        return features[:, :, None, None, None]

    projection.forward = project


def batch_vision(policy, compile_backend: str | None = None) -> None:
    """视觉编码：同尺寸的多张图合成一批做注意力，位置编码按图像尺寸缓存。

    原实现在没有 Flash Attention 时，每层把各张图切开逐张算，每次都要把长度从 GPU 取回 CPU。
    图与图之间本来就不互相注意，合批不改变计算内容。图像尺寸不一致或不是单帧时走原路径。
    """
    from transformers.models.qwen3_vl.modeling_qwen3_vl import apply_rotary_pos_emb_vision

    visual = policy.model.backbone.model.visual
    original = visual.forward
    merge = visual.spatial_merge_size ** 2
    taps = list(visual.deepstack_visual_indexes)

    def attention(attn, x, cos, sin):
        images, n, _ = x.shape
        q, k, v = attn.qkv(x).reshape(images, n, 3, attn.num_heads, -1).unbind(2)
        q, k = apply_rotary_pos_emb_vision(q, k, cos, sin)
        q, k, v = (t.transpose(1, 2) for t in (q, k, v))
        out = F.scaled_dot_product_attention(q, k, v, scale=attn.scaling)
        return attn.proj(out.transpose(1, 2).reshape(images, n, -1))

    def blocks(x, cos, sin):
        outputs = []
        for i, blk in enumerate(visual.blocks):
            x = x + attention(blk.attn, blk.norm1(x), cos, sin)
            x = x + blk.mlp(blk.norm2(x))
            if i in taps:
                outputs.append(visual.deepstack_merger_list[taps.index(i)](x.flatten(0, 1)))
        return (visual.merger(x.flatten(0, 1)), *outputs)

    run = torch.compile(blocks, backend=compile_backend) if compile_backend else blocks
    cache = {}

    def forward(hidden_states, grid_thw, **kwargs):
        grid = tuple(map(tuple, grid_thw.tolist()))
        t, h, w = grid[0]
        if len(set(grid)) != 1 or t != 1 or (h * w) % merge or visual.training:
            return original(hidden_states, grid_thw, **kwargs)
        if grid not in cache:
            rotary = visual.rot_pos_emb(grid_thw)[: h * w]
            emb = torch.cat((rotary, rotary), dim=-1)
            cache.clear()   # 只留最近一种尺寸
            cache[grid] = (visual.fast_pos_embed_interpolate(grid_thw), emb.cos(), emb.sin())
        position, cos, sin = cache[grid]
        x = visual.patch_embed(hidden_states) + position
        merged, *deepstack = run(x.reshape(len(grid), h * w, -1), cos, sin)
        return merged, deepstack

    visual.forward = forward


def cache_dit(policy, compile_backend: str | None = None) -> None:
    """动作头：去噪各步之间不变的量只算一次。

    - 交叉注意力的 K/V 只取决于这次请求的图像和文本特征，每次请求算一次，各去噪步共用。
      缓存在每次请求开始和结束时都清空，绝不跨请求：否则机器人会按旧画面行动。
    - 每层的 AdaLN 缩放、平移只取决于去噪步，启动时按步算好。
    - K/V 作为参数传进编译后的函数，不藏在模型里，避免被编译固定成旧值。
    """
    head = policy.model.action_head
    dit = head.model
    steps = head.num_inference_timesteps
    layers = list(dit.transformer_blocks)
    cross = layers[0::2]
    if not dit.config.interleave_self_attention or dit.training or len(layers) % 2:
        raise ValueError("DiT 结构不符：需要推理模式、交叉与自注意力交替")
    for block in layers:
        a = block.attn1
        if (a.residual_connection or a.rescale_output_factor != 1 or a.group_norm is not None
                or a.spatial_norm is not None or a.norm_cross or a.norm_q is not None or a.norm_k is not None
                or block.pos_embed is not None or block.norm_type != "ada_norm"):
            raise ValueError("DiT 注意力结构不符")

    def split(attn, x):
        return x.view(x.shape[0], x.shape[1], attn.heads, -1).transpose(1, 2)

    with torch.inference_mode():   # 各去噪步的 AdaLN 参数：(步, 层, 1, 2C) 和 (步, 1, 2C)
        device = next(dit.parameters()).device
        expected = [int(t / float(steps) * head.num_timestep_buckets) for t in range(steps)]
        tembs = [dit.timestep_encoder(torch.full((1,), t, device=device)) for t in expected]
        mods = [torch.stack([b.norm1.linear(b.norm1.silu(t)) for b in layers]) for t in tembs]
        tails = [dit.proj_out_1(F.silu(t)) for t in tembs]

    def prefill(features):
        # 没有融合内核时 PyTorch 会把 BF16 注意力转成 FP32 算，这里提前转好，免得每步重转
        return torch.stack([p for b in cross for p in (split(b.attn1, b.attn1.to_k(features)),
                                                       split(b.attn1, b.attn1.to_v(features)))]).float()

    def core(x, kv, mod, tail, text_mask, image_mask):
        for i, b in enumerate(layers):
            a = b.attn1
            scale, shift = mod[i].chunk(2, dim=1)
            h = b.norm1.norm(x) * (1 + scale[:, None]) + shift[:, None]
            q = split(a, a.to_q(h)).float()
            if i % 2:
                k, v, mask = split(a, a.to_k(h)).float(), split(a, a.to_v(h)).float(), None
            else:
                k, v = kv[i], kv[i + 1]   # 第 i 层（偶数）的 K、V 正好在 i、i+1
                mask = text_mask if i % (2 * dit.attend_text_every_n_blocks) == 0 else image_mask
            h = F.scaled_dot_product_attention(q, k, v, attn_mask=mask).to(x.dtype)
            x = a.to_out[0](h.transpose(1, 2).flatten(2)) + x
            x = b.ff(b.norm3(x)) + x
        shift, scale = tail.chunk(2, dim=1)
        return dit.proj_out_2(dit.norm_out(x) * (1 + scale[:, None]) + shift[:, None])

    run = torch.compile(core, backend=compile_backend) if compile_backend else core
    state = {"kv": None, "step": 0, "checked": 0}
    original = head.get_action_with_features

    def clear():
        state["kv"], state["step"] = None, 0

    def per_request(*args, **kwargs):
        clear()
        try:
            return original(*args, **kwargs)
        finally:
            clear()

    def forward(hidden_states, encoder_hidden_states, timestep=None, image_mask=None,
                backbone_attention_mask=None, **kwargs):
        if kwargs or hidden_states.shape[0] != 1 or head.num_inference_timesteps != steps:
            raise ValueError("cache_dit 只支持批量 1、固定去噪步数，收到额外参数 %s" % sorted(kwargs))
        i = state["step"]
        if state["checked"] < steps:   # 首次请求核对步号与时间步一致；以后不再从 GPU 取值
            if int(timestep[0]) != expected[i]:
                raise ValueError("去噪时间步与预计不符")
            state["checked"] += 1
        if state["kv"] is None:
            state["kv"] = prefill(encoder_hidden_states)
            state["masks"] = (((~image_mask) & backbone_attention_mask)[:, None, None],
                              (image_mask & backbone_attention_mask)[:, None, None])
        state["step"] = i + 1
        return run(hidden_states, state["kv"], mods[i], tails[i], *state["masks"])

    head.get_action_with_features = per_request
    dit.forward = forward


def fast_backbone(policy, compile_backend: str | None = None) -> None:
    """语言侧：任务描述和图像尺寸固定，位置编码、掩码和图像词位置只算一次；不算词表层和生成缓存。

    可与 batch_vision 叠加。文本或图像尺寸变化时重新缓存。每次重新缓存都会先用原实现
    跑一遍核对，结果不逐值相同就退回原实现。
    """
    from transformers.feature_extraction_utils import BatchFeature
    from transformers.masking_utils import create_causal_mask

    backbone = policy.model.backbone
    vlm = backbone.model
    inner, lm, visual = vlm.model, vlm.model.language_model, vlm.model.visual
    layers = list(lm.layers)
    original = backbone.forward

    def core(text, images, cos, sin, mask, where, *deepstack):
        x = text.index_copy(1, where, images[None])
        for i, layer in enumerate(layers):
            h, _ = layer.self_attn(hidden_states=layer.input_layernorm(x), position_embeddings=(cos, sin),
                                   attention_mask=mask)
            x = x + h
            x = x + layer.mlp(layer.post_attention_layernorm(x))
            if i < len(deepstack):
                x = x.index_add(1, where, deepstack[i][None])
        return x

    run = torch.compile(core, backend=compile_backend) if compile_backend else core
    state = {"fixed": None, "args": None, "masks": None}
    keys = ("input_ids", "attention_mask", "image_grid_thw")

    def features(fn, vl_input):
        images, deepstack = visual(vl_input["pixel_values"].type(visual.dtype), grid_thw=vl_input["image_grid_thw"])
        text = state["args"][0]
        return fn(text, images.to(text.dtype), *state["args"][1:], *(d.to(text.dtype) for d in deepstack))

    def prepare(vl_input):
        ids, attention, grid = (vl_input[k] for k in keys)
        text = inner.get_input_embeddings()(ids)
        position_ids, _ = inner.get_rope_index(ids, grid, None, attention_mask=attention)
        cos, sin = lm.rotary_emb(text, position_ids)
        mask = create_causal_mask(config=lm.config, input_embeds=text, attention_mask=attention,
                                  cache_position=torch.arange(ids.shape[1], device=ids.device),
                                  past_key_values=None, position_ids=position_ids[0])
        is_image = ids == vlm.config.image_token_id
        state["args"] = (text, cos, sin, mask, is_image[0].nonzero()[:, 0])
        state["masks"] = {"backbone_attention_mask": attention == 1, "image_mask": is_image}
        state["fixed"] = [vl_input[k].clone() for k in keys]
        if ids.shape[0] != 1 or not torch.equal(features(core, vl_input), original(vl_input)["backbone_features"]):
            state["args"] = None
            print("[警告] 语言侧加速与原实现结果不同，已退回原实现", flush=True)

    def forward(vl_input):
        backbone.set_frozen_modules_to_eval_mode()
        if state["fixed"] is None or not all(torch.equal(vl_input[k], f) for k, f in zip(keys, state["fixed"])):
            prepare(vl_input)
        if state["args"] is None:
            return original(vl_input)
        return BatchFeature(data={"backbone_features": features(run, vl_input), **state["masks"]})

    backbone.forward = forward
