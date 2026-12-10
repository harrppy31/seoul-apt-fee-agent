-- 90_team_roles.sql : 공유 DB(Neon 등)에서 팀원 계정 만들기. 소유자(파이프라인 실행자)가 한 번만 실행.
-- 비밀번호는 여기 적지 말고 실행할 때 바꿔 넣는다. 이 파일은 git 에 올려도 되지만 실제 비밀번호는 올리지 않는다.
-- <owner> = 파이프라인을 돌리는 계정 이름 (Neon 기본값은 neondb_owner)

-- 1) LLM·FastAPI 용: 읽기 전용
CREATE ROLE fee_reader LOGIN PASSWORD '바꿀_비밀번호_1';
GRANT CONNECT ON DATABASE neondb TO fee_reader;
GRANT USAGE ON SCHEMA public TO fee_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO fee_reader;
-- load_db.py 가 테이블을 다시 만들어도 권한이 유지되도록
ALTER DEFAULT PRIVILEGES FOR ROLE <owner> IN SCHEMA public GRANT SELECT ON TABLES TO fee_reader;

-- 2) 마트 개발용: 전부 읽기 + 자기 마트 테이블 만들기
CREATE ROLE fee_dev LOGIN PASSWORD '바꿀_비밀번호_2';
GRANT CONNECT ON DATABASE neondb TO fee_dev;
GRANT USAGE, CREATE ON SCHEMA public TO fee_dev;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO fee_dev;
ALTER DEFAULT PRIVILEGES FOR ROLE <owner> IN SCHEMA public GRANT SELECT ON TABLES TO fee_dev;
-- fee_dev 가 만든 마트를 reader 도 읽도록
ALTER DEFAULT PRIVILEGES FOR ROLE fee_dev IN SCHEMA public GRANT SELECT ON TABLES TO fee_reader;
