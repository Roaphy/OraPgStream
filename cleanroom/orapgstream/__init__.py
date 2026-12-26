# Copyright 2026 Mustafa Hassan
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Clean-room OraPgStream / PgApply implementation.

This package streams row changes from Oracle LogMiner to PostgreSQL.
It is written from documented behavior only and uses a safe design:

* Database passwords come from environment variables, never from config files.
* SQL literals are moved to bind parameters before execution.
* Oracle SQL is translated on the syntax tree, never with text patterns on data.
* Statements without a usable WHERE clause are rejected, not applied.
"""

__version__ = "0.1.0"
