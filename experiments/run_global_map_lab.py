#!/usr/bin/env python3
"""Run the Global server with file-based transfers and placement for a local map lab."""

import argparse
from functools import partial
import json
from pathlib import Path
import sqlite3
import struct

from pwm.game.global_game import GlobalGameServer, load_scene, record, valid_position
from pwm.protocol.global_wire import integer, real
from pwm.api.local_world import main as run_world


FORCE_POSITION = 12856


class MapLabServer(GlobalGameServer):
    def __init__(self, *args, profiles, request_path, **options):
        self.profiles = profiles
        self.request_path = request_path
        self.processing_path = request_path.with_suffix(request_path.suffix + ".processing")
        super().__init__(*args, **options)

    def reposition_role(self, account_id, role_id, scene_class, position):
        if not valid_position(position):
            return None
        account = self.world.account_for_session(account_id)
        if account is None:
            return None
        with account.lock:
            handler = self.active_handler(account, role_id)
            if handler is None or handler.scene.class_id != scene_class or handler.scene.ground is None:
                return None
            scene = handler.scene
            try:
                entry = struct.unpack("<3f", struct.pack("<3f", *position))
                position = scene.ground.resolve_entry(entry)
            except ValueError:
                return None
            self.save_position(account.id, role_id, position, scene=scene, ground_profile=scene.ground_profile)
            handler.position = position
            coordinates = b"".join(real(field, value) for field, value in enumerate(position, 2))
            handler.reply(FORCE_POSITION, integer(1, role_id) + coordinates)
            return position

    def service_actions(self):
        """Process one diagnostic request and report storage or input errors.

        Keep the listener available for subsequent requests after a failure.
        """
        super().service_actions()
        try:
            self.request_path.replace(self.processing_path)
        except FileNotFoundError:
            return
        except OSError as error:
            record("map_test_error", reason=type(error).__name__)
            return
        try:
            request = json.loads(self.processing_path.read_text(encoding="utf-8"))
            if not isinstance(request, dict):
                raise ValueError("Expected a map transfer request object")
            account = request["account_id"]
            role = request["role_id"]
            destination = request["scene_class"]
            if (not isinstance(account, str) or not account or type(role) is not int or role <= 0
                    or type(destination) is not int or not 0 < destination < 2**31):
                raise ValueError("Invalid transfer request")
            if "position" in request:
                position = self.reposition_role(account, role, destination, request["position"])
                instance = self.scenes[destination].instance if position is not None else None
                record("map_test_point", scene=destination, role_id=role, instance=instance, position=position)
                return
            if destination not in self.scenes:
                scene = load_scene(self.profiles / f"{destination}.json")
                if scene.class_id != destination:
                    raise ValueError("Profile class mismatch")
                if scene.exit_to is not None:
                    if scene.exit_to not in self.scenes:
                        raise ValueError("Profile exit destination is missing from the game profiles")
                    scene.validate_exit(self.scenes[scene.exit_to])
                self.scenes[destination] = scene
            moved = self.transfer_role(account, role, destination)
            record("map_test_result", destination=destination, role_id=role, transferred=moved)
        except (OSError, ValueError, KeyError, sqlite3.Error) as error:
            record("map_test_error", reason=type(error).__name__)
        finally:
            self.processing_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     epilog="See local_world.py --help for the other server options.")
    parser.add_argument("--map-profiles", required=True, type=Path, help="directory of class-numbered scene profiles")
    parser.add_argument("--map-request", required=True, type=Path, help="local JSON transfer request path")
    args, server_args = parser.parse_known_args()
    if not args.map_profiles.is_dir() or not args.map_request.parent.is_dir():
        parser.error("The map profiles and request directories must exist")
    run_world(server_args, game_factory=partial(MapLabServer, profiles=args.map_profiles,
                                                request_path=args.map_request))


if __name__ == "__main__":
    main()
