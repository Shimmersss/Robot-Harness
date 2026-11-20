// Send complete Quest pose datagrams over the ADB byte stream.
package main

import (
	"encoding/binary"
	"net"
	"os"
	"time"
)

func main() {
	socket, err := net.Dial("udp4", "127.0.0.1:10019")
	if err != nil {
		os.Exit(1)
	}
	defer socket.Close()
	if _, err := socket.Write([]byte("hi")); err != nil {
		os.Exit(1)
	}
	frame := make([]byte, 65537)
	for {
		socket.SetReadDeadline(time.Now().Add(6 * time.Second))
		n, err := socket.Read(frame[2:])
		if err != nil {
			return
		}
		binary.BigEndian.PutUint16(frame[:2], uint16(n))
		if _, err := os.Stdout.Write(frame[:2+n]); err != nil {
			return
		}
	}
}
