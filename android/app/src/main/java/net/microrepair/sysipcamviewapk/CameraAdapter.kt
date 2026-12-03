// Copyright 2026 Jose Rodriguez Arroyo
// SPDX-License-Identifier: Apache-2.0
package net.microrepair.sysipcamviewapk

import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.RecyclerView
import net.microrepair.sysipcamviewapk.databinding.ItemCameraTileBinding

/**
 * Grid of camera tiles. Tap = select, double-tap = open single view (mirrors
 * desktop grid click/double-click). Each tile binds its own PlayerView to the
 * camera's CameraSession (live RTSP stream).
 */
class CameraAdapter(
    private val sessionFor: (Camera) -> CameraSession,
    private val onSingle: (Camera) -> Unit,
    private val onLong: (Camera) -> Unit,
) : RecyclerView.Adapter<CameraAdapter.TileViewHolder>() {

    private val items = mutableListOf<Camera>()
    private val motion = mutableSetOf<Long>()

    /** Camera currently shown full screen: its tile holds no stream (-1 = none). */
    var fullScreenId: Long = -1

    class TileViewHolder(val binding: ItemCameraTileBinding) : RecyclerView.ViewHolder(binding.root) {
        var session: CameraSession? = null
    }

    fun submit(cameras: List<Camera>) {
        val old = items.toList()
        items.clear()
        items.addAll(cameras)
        DiffUtil.calculateDiff(object : DiffUtil.Callback() {
            override fun getOldListSize() = old.size
            override fun getNewListSize() = items.size
            override fun areItemsTheSame(o: Int, n: Int) = old[o].id == items[n].id
            override fun areContentsTheSame(o: Int, n: Int) = old[o] == items[n]
        }).dispatchUpdatesTo(this)
    }

    /** Rebind one tile (its session was replaced, e.g. after editing the camera). */
    fun rebind(cameraId: Long) {
        val pos = items.indexOfFirst { it.id == cameraId }
        if (pos >= 0) notifyItemChanged(pos)
    }

    /** Show / hide the red MOTION badge on a tile. */
    fun setMotion(cameraId: Long, active: Boolean) {
        val changed = if (active) motion.add(cameraId) else motion.remove(cameraId)
        if (!changed) return
        val pos = items.indexOfFirst { it.id == cameraId }
        if (pos >= 0) notifyItemChanged(pos, PAYLOAD_MOTION)
    }

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): TileViewHolder =
        TileViewHolder(ItemCameraTileBinding.inflate(LayoutInflater.from(parent.context), parent, false))

    override fun getItemCount() = items.size

    override fun onBindViewHolder(holder: TileViewHolder, position: Int, payloads: MutableList<Any>) {
        if (payloads.contains(PAYLOAD_MOTION)) {
            holder.binding.tileMotion.visibility = if (items[position].id in motion) View.VISIBLE else View.GONE
            return
        }
        super.onBindViewHolder(holder, position, payloads)
    }

    override fun onBindViewHolder(holder: TileViewHolder, position: Int) {
        val cam = items[position]
        val b = holder.binding
        b.tileName.text = cam.name
        b.tileMotion.visibility = if (cam.id in motion) View.VISIBLE else View.GONE

        if (!cam.enabled || cam.id == fullScreenId) {
            // disabled (or open full screen): no session, no stream on the tile
            holder.session?.detach(b.tilePlayer)
            holder.session = null
            b.tilePlayer.player = null
            b.tilePlayer.visibility = View.INVISIBLE
            b.tileMotion.visibility = View.GONE
            b.tileRoot.alpha = 0.55f
            b.tileStatus.text = b.root.context.getString(
                if (!cam.enabled) R.string.camera_disabled else R.string.camera_fullscreen
            )
            b.tileStatus.visibility = View.VISIBLE
        } else {
            b.tilePlayer.visibility = View.VISIBLE
            b.tileRoot.alpha = 1f
            // live video: bind this tile's PlayerView to the camera's session
            val session = sessionFor(cam)
            if (holder.session !== session) {
                holder.session?.detach(b.tilePlayer)
                holder.session = session
            }
            session.attach(b.tilePlayer)
            session.onStatus = { text ->
                b.tileStatus.text = text ?: ""
                b.tileStatus.visibility = if (text == null) View.GONE else View.VISIBLE
            }
        }

        var lastTap = 0L
        b.tileRoot.setOnClickListener {
            val now = System.currentTimeMillis()
            if (now - lastTap < 350) {
                if (cam.enabled) onSingle(cam)
                lastTap = 0
            } else {
                lastTap = now
            }
        }
        b.tileRoot.setOnLongClickListener { onLong(cam); true }
    }

    override fun onViewRecycled(holder: TileViewHolder) {
        holder.session?.detach(holder.binding.tilePlayer)
        holder.session = null
        super.onViewRecycled(holder)
    }

    companion object {
        private const val PAYLOAD_MOTION = "motion"
    }
}
