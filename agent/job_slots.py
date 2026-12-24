"""Chay nhieu viec cung luc tren mot may, moi viec mot luong. So viec toi da do nguoi dung chon trong app (May tram),
server bao cho agent trong moi cau tra loi."""
import threading


class JobSlots:
    def __init__(self, run, limit=1):
        """run(job) lam mot viec toi khi xong, tu bao loi ve server chu khong nem ra ngoai."""
        self.run, self.limit = run, limit
        self._cond = threading.Condition()
        self._jobs = {}  # {id viec: luong}

    def start(self, job):
        # daemon: Ctrl+C hay tat agent thi dung ngay, lan chay sau don phan do dang
        t = threading.Thread(target=self._work, args=(job,), name=f"job-{job['id']}", daemon=True)
        with self._cond:
            self._jobs[job["id"]] = t
        t.start()

    def _work(self, job):
        try:
            self.run(job)
        finally:
            with self._cond:
                del self._jobs[job["id"]]
                self._cond.notify_all()

    def held(self):
        """Id cac viec dang chay, cu truoc."""
        with self._cond:
            return list(self._jobs)

    def full(self):
        with self._cond:
            return len(self._jobs) >= self.limit

    def set_limit(self, n):
        with self._cond:
            if n != self.limit:
                self.limit = max(1, n)
                self._cond.notify_all()

    def wait_free(self):
        """Cho toi khi con cho cho mot viec nua."""
        with self._cond:
            while len(self._jobs) >= self.limit:
                self._cond.wait(1)  # khong cho vo han: tren Windows, Ctrl+C chi vao duoc giua hai lan cho
