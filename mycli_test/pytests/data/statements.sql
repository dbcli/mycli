select 1;

SELECT * FROM t WHERE a = 'x;y' AND b = "x;y" AND `c;d` = 1;

insert into t values (1, 'it''s;'), (2, 'it\'s;'), (3, 'C:\\');

insert into t values (N'a;b', _utf8mb4'a;b', x'3b', b'1', 0x3b);

select 'two
lines; one string';

select '😀;', 'zażółć;';

select '-- a;', '# b;', '/* c; */' from t;

-- a comment; before the statement
select 1;

# a comment; before the statement
select 1;

/* a comment; before
the statement */ select 1;

select /* a comment; in the statement */ 1;

select 1 -- a comment; in the statement
+ 1;

select 5--1;

select 1 from t where a = 'let''s GO' and GO = 1;

select 1 GO;

select begin from t;

select t.begin, t.end from t order by begin;

insert into t (begin) values (1);

update t set begin = 1 where id = 1;

create table t (id int, begin datetime);

create table event (begin datetime);

create index event on t (begin);

alter table t add begin datetime;

create definer=event@localhost view v as select begin from t;

select case when a = 1 then 'x;' else 'y;' end from t;

select if(a, 1, 2), repeat('a;', 3) from t;

drop table if exists t;

create table if not exists t (a int);

begin;

begin work;

start transaction;

commit;

set @a = 1, @b := 2;

call p('a;b');

prepare s from 'select 1; select 2';

lock tables t write;

load data infile 'a;b' into table t fields terminated by ';';

/*!40101 SET NAMES utf8mb4 */;

/*!50003 CREATE PROCEDURE p() BEGIN SELECT 1; SELECT 2; END */;

/*+ a hint; */ select 1;

with x as (select ';' as a) select * from x;

create procedure p() select 1;

create procedure p() begin end;

create procedure p() begin select 1; select 2; end;

create or replace procedure p() begin begin select 1; end; select 2; end;

create definer=`a;b`@`%` procedure p() begin select ';'; select 2; end;

create definer=role procedure p() begin select 1; select 2; end;

create definer = server@localhost trigger x before insert on t for each row begin set @a = 1; set @b = 2; end;

create procedure p() comment 'a; begin' begin select 1; end;

create procedure p() l: begin select 1; leave l; end l;

create procedure p() begin declare a int default 1; declare exit handler for sqlexception begin rollback; end; select a; end;

create procedure p(a int) begin if a then select 1; elseif a = 2 then select 2; else select 3; end if; select 4; end;

create procedure p(a int) begin if a then if a > 1 then select 1; end if; end if; select 2; end;

create procedure p() begin set @a = if(1, 2, 3); drop table if exists t; select 4; end;

create procedure p() begin set @a = repeat('a', 2); set @b = replace('a', 'b', 'c'); end;

create procedure p(a int) begin while a > 0 do set a = a - 1; end while; select a; end;

create procedure p(a int) begin repeat set a = a - 1; until a = 0 end repeat; select a; end;

create procedure p(a int) begin l: loop set a = a - 1; if a = 0 then leave l; end if; end loop l; select a; end;

create procedure p(a int) begin case a when 1 then select 1; else select 2; end case; select 3; end;

create procedure p(a int) begin select case a when 1 then 2 end; set @a = case when a then 1 else 2 end; end;

create procedure p() begin declare continue handler for not found, 1062 begin end; declare exit handler for sqlwarning set @a = 1; select 1; end;

create procedure p(a int) begin select case when a then repeat('a', 2) else if(a, 1, 2) end; select case when a then case when 1 then 2 end end; end;

create procedure p(a int) begin case when a then if a = 1 then select 1; end if; else begin select 2; end; end case; select 3; end;

create procedure p(a int) begin if (a) then select 1; end if; repeat set a = a - 1; until a = 0 end repeat; end;

create function f() returns int deterministic begin declare a int; set a = 1; return a; end;

create event e on schedule every 1 day do begin delete from t; select 1; end;

alter event e do begin delete from t; select 1; end;

begin not atomic select 1; select 2; end;

l: begin not atomic select 1; select 2; end;
