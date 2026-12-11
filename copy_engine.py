

    def process_snapshot(self, snap: TokenSnapshot) -> str:
        self._load_state()

        if self.kill_all_active:
            return f"⛔ [{snap.symbol}] متوقف بالكامل: تم تفعيل إيقاف الطوارئ (وصول المستخدم)."

        sym = snap.symbol
        existing = self.positions.get(sym)

        if not existing or existing.status != "OPEN":
            passed, failed_reasons = self.check_six_conditions(snap)
            if not passed:
                return f"⏭️ [{sym}] لم يُنسخ الشراء — الأسباب: " + " | ".join(failed_reasons)

            self.positions[sym] = CopiedPosition(
                symbol=sym,
                smart_wallet=snap.smart_wallet,
                entry_price=snap.current_price,
                highest_price=snap.current_price,
                trailing_stop_active=False,
                trailing_stop_price=None,
                status="OPEN",
            )
            self._save_state()
            return (
                f"🟢 [{sym}] تم نسخ الشراء بنجاح (اجتاز الشروط الستة) | "
                f"المحفظة: {snap.smart_wallet} | الدخول: {snap.current_price}"
            )

        if snap.current_price > existing.highest_price:
            existing.highest_price = snap.current_price

        if snap.current_price < existing.entry_price:
            existing.status = "CLOSED"
            self._save_state()
            return (
                f"🔴 [{sym}] خروج فوري بسبب انخفاض السعر عن الدخول "
                f"({snap.current_price} < {existing.entry_price})"
            )

        if snap.volume_ratio_vs_avg >= self.volume_spike_threshold:
            existing.trailing_stop_active = True
            new_trail = existing.highest_price * (1.0 - self.trailing_trail_pct)
            if existing.trailing_stop_price is None or new_trail > existing.trailing_stop_price:
                existing.trailing_stop_price = new_trail

        if existing.trailing_stop_active and existing.trailing_stop_price is not None:
            if snap.current_price <= existing.trailing_stop_price:
                existing.status = "CLOSED"
                self._save_state()
                return (
                    f"🟡 [{sym}] خروج عبر إيقاف الخسارة المتحرك عند {snap.current_price} "
                    f"(مستوى الوقف المتحرك: {existing.trailing_stop_price:.6f})"
                )

        if not snap.smart_wallet_still_holding:
            existing.status = "CLOSED"
            self._save_state()
            return f"🟠 [{sym}] خروج لأن المحفظة الذكية ({snap.smart_wallet}) لم تعد تحتفظ بالصفقة."

        trail_info = (
            f"مفعّل (الوقف: {existing.trailing_stop_price:.6f})"
            if existing.trailing_stop_active and existing.trailing_stop_price is not None
            else "غير مفعّل"
        )
        self._save_state()
        return (
            f"🔵 [{sym}] احتفاظ بالصفقة | الدخول: {existing.entry_price} | "
            f"الحالي: {snap.current_price} | حجم التداول: x{snap.volume_ratio_vs_avg:.2f} | "
            f"الوقف المتحرك: {trail_info}"
        )
