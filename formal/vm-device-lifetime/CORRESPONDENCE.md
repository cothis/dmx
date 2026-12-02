# Correspondence

| Model action | Implementation | Abstraction |
|---|---|---|
| Begin | `Sources/DMXCore/HV/VirtioBalloon.swift::VirtioBalloon.drain`, `Sources/DMXCore/HV/VirtioMem.swift::VirtioMem.drain`, `Sources/DMXCore/HV/VirtioNet.swift::VirtioNet.transmit`, `Sources/DMXCore/HV/VirtioVsock.swift::VirtioVsock.receiveFromGuest` | One queued callback covers a finite drain |
| Finish | `Sources/DMXCore/HV/Virtio.swift::GuestRAM` access and `Sources/DMXCore/HV/Machine.swift::Machine.release`, `Sources/DMXCore/HV/Machine.swift::Machine.setSPI` | Raw memory use followed by one atomic Hypervisor operation |
| Stop | `Sources/DMXCore/HV/Machine.swift::Machine.stop`, vCPU halt and `Sources/DMXCore/HV/Machine.swift::Machine.threads` notify | All guest intake has ended before barriers |
| Destroy | Device stop barriers (`Sources/DMXCore/HV/VirtioBalloon.swift::VirtioBalloon.stop` and the other devices' stop) followed by `Sources/DMXCore/HV/Machine.swift::Machine.destroyVM` | Serial queue sync waits for callback completion; VM alive closes under map lock |
| Reboot | `Sources/DMXCore/Daemon/Daemon.swift::Daemon.running` and `Sources/DMXCore/Daemon/Daemon.swift::Daemon.boot` | The next VM occupies the process's global Hypervisor slot |
| External | A captured `Sources/DMXCore/HV/Machine.swift::Machine.setBalloonTarget`, resulting `Sources/DMXCore/HV/Machine.swift::Machine.setSPI` | Late caller independent of queue drain |
| Complete/Terminated | `Sources/DMXCore/HV/Machine.swift::Machine.waitUntilStopped` and caller completion | Reachability witness, no liveness claim |

Queue draining and the alive guard are independently mutated. The guard alone cannot protect raw
RAM touched by a callback; queue draining alone cannot fence an external stale interrupt caller.
DeviceStopTests demonstrates the real missing barrier; the forced old.release probe also makes a real successor fail to boot when its guard is removed.
The frequency of natural overlap was not measured.
